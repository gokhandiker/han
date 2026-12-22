import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import han  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
REPO = Path(__file__).resolve().parent.parent
PY = os.path.basename(sys.executable)

# A tiny define module: stages draft -> review -> approved, two tasks, state in han/fake.json. FAKE_MODE (env) breaks it.
FAKE_DEFINE_PY = """\
import json, os, sys, time
action, project, inp, outp = sys.argv[1], sys.argv[3], sys.argv[5], sys.argv[7]
mode = os.environ.get("FAKE_MODE", "")
d = json.load(open(inp))
if (mode != "legacy" or action != "scaffold") and d.get("docs_base"):
    project = d["docs_base"]
st_path = os.path.join(project, "han", "fake.json")
STAGES = ["draft", "review", "approved"]

def load():
    return json.load(open(st_path))

def save(s):
    json.dump(s, open(st_path, "w"))

def done(res, code=0):
    json.dump(res, open(outp, "w"))
    sys.exit(code)

if mode == "sleep":
    time.sleep(30)
if mode == "nowrite":
    sys.exit(0)
if mode == "junk":
    open(outp, "w").write("not json")
    sys.exit(0)
if action == "scaffold":
    if mode == "scaffold-fail":
        done({"contract": "define-scaffold-result/v1", "status": "fail", "files": [], "stage": "draft",
              "lane": d["lane"], "summary": "no thanks"}, 1)
    os.makedirs(os.path.join(project, "han"), exist_ok=True)
    save({"stage": "draft", "lane": d["lane"], "language": d["language"], "name": d["name"],
          "tasks": [{"id": "T1", "done": False}, {"id": "T2", "done": False}], "decisions": [], "notes": []})
    open(os.path.join(project, "han", "fake.md"), "w").write("# " + d["name"] + "\\n")
    files = ["han/fake.json", "han/fake.md"] + (["../outside.txt"] if mode == "escape" else [])
    done({"contract": "define-scaffold-result/v1", "status": "ok", "files": files, "stage": "draft", "lane": d["lane"],
          "summary": "scaffolded"})
s = load()
if action == "report":
    ready = s["stage"] == "approved"
    tasks = [{"id": t["id"], "text": "do " + t["id"], "parallel": t["id"] == "T2", "refs": ["G1.1"], "done": t["done"],
              "owns": []} for t in s["tasks"]]
    n_done = sum(t["done"] for t in tasks)
    rep = {"contract": "define-report/v1", "method": "fake", "stage": s["stage"], "stages": STAGES, "lane": s["lane"],
           "ready": ready,
           "gate": {"ok": ready, "errors": [] if ready else ["not approved yet"], "warnings": [], "open_items": len(tasks) - n_done},
           "requirements": [{"id": "G1", "title": "Goal", "acceptance": [{"id": "G1.1", "text": "it works"}]}],
           "tasks": tasks, "docs": {"how": "han/fake.md", "decisions": None, "all": ["han/fake.md"]},
           "next": {"text": "Run /han:build", "command": "/han:build"} if ready else {"text": "Approve it", "command": "/han:idea"},
           "status_line": f"{s['stage']}, {n_done}/{len(tasks)} tasks done"}
    if mode == "badreport":
        del rep["tasks"]
    done(rep)
if action == "gate":
    to, ok_user = d["to"], d["approved_by_user"]
    errors = []
    if to in STAGES:
        if to == "approved" and not ok_user and STAGES.index(s["stage"]) < 2:
            errors.append("approval by the user is required")
        else:
            s["stage"] = to
            save(s)
    elif to == "build":
        errors = [] if s["stage"] == "approved" else ["not approved yet"]
    elif to == "done":
        errors = [] if all(t["done"] for t in s["tasks"]) else ["tasks open"]
    else:
        errors = ["unknown target " + to]
    done({"contract": "define-gate-result/v1", "ok": not errors, "errors": errors, "warnings": [], "stage": s["stage"]},
         0 if not errors else 1)
errors, applied = [], 0
for a in d["actions"]:
    if a["type"] in ("task_done", "task_reopen"):
        t = next((x for x in s["tasks"] if x["id"] == a["id"]), None)
        if t is None:
            errors.append("unknown task " + a["id"])
            continue
        t["done"] = a["type"] == "task_done"
    elif a["type"] == "decision":
        s["decisions"].append(a["text"])
    else:
        s["notes"].append([a["doc"], a["text"]])
    applied += 1
save(s)
done({"contract": "define-update-result/v1", "ok": not errors, "applied": applied, "errors": errors}, 1 if errors else 0)
"""


def fake_define_manifest(name="fake", **over):
    slot = {"slot": "define",
            "entry": {"type": "cli", "argv": [PY, "${MODULE_ROOT}/fake_define.py", "{action}", "--project", "{project}",
                                              "--input", "{input}", "--output", "{output}"]},
            "guides": {"idea": "${MODULE_ROOT}/guides/idea.md", "define": "${MODULE_ROOT}/guides/define.md"},
            "lanes": ["standard", "quick"], "default_lane": "standard", "timeout_s": 60, "docs_base": True}
    slot.update(over)
    return {"schema": 1, "name": name, "version": "0.1.0", "summary": "A fake method.", "slots": [slot]}


def write_fake_define(base, name="fake", **over):
    d = Path(base) / name
    (d / "guides").mkdir(parents=True, exist_ok=True)
    (d / "fake_define.py").write_text(FAKE_DEFINE_PY)
    (d / "guides" / "idea.md").write_text("Idea guide of " + name + "\n")
    (d / "guides" / "define.md").write_text("Define guide of " + name + "\n")
    (d / "han-module.json").write_text(json.dumps(fake_define_manifest(name, **over)))
    return d


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.roots = self.tmp / "roots"
        self.roots.mkdir()
        (self.tmp / "no-builtins").mkdir()
        env = mock.patch.dict(os.environ, {"HAN_HOME": str(self.home), "HAN_TODAY": "2026-01-02",
                                           "PATH": os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")})
        env.start()
        self.addCleanup(env.stop)
        for name, val in (("TEMPLATES_DIR", FIX / "templates"), ("DEFAULTS_DIR", FIX / "defaults"),
                          ("BUILTIN_MODULES_DIR", self.tmp / "no-builtins")):
            p = mock.patch.object(han, name, val)
            p.start()
            self.addCleanup(p.stop)

    def run_han(self, *argv):
        o, e = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
            code = han.main(list(argv))
        return code, o.getvalue(), e.getvalue()

    def ok(self, *argv):
        code, o, e = self.run_han(*argv)
        self.assertEqual(code, 0, e)
        return json.loads(o) if o.strip() else None

    def init_with_roots(self):
        self.ok("init")
        cfg = json.loads((self.home / "config.json").read_text())
        cfg["roots"] = [
            {"id": "personal", "path": str(self.roots / "p"), "kind": "personal", "description": ""},
            {"id": "work", "path": str(self.roots / "w"), "kind": "work", "description": ""},
        ]
        (self.home / "config.json").write_text(json.dumps(cfg))

    def use_fake_method(self, name="fake", **over):
        """Register the fake define module as a user module and make it the default method."""
        if not (self.home / "config.json").exists():
            self.init_with_roots()
        d = write_fake_define(self.tmp / "mods", name, **over)
        self.ok("module", "add", "--path", str(d))
        self.ok("config", "set", "default_method", name)
        return d

    def make_project(self, name="demo", phase="define", kind="personal", method="fake", lane="standard", stage="draft", **extra):
        """A registry entry with an (empty) project folder; no method documents."""
        if not (self.home / "projects.json").exists():
            self.init_with_roots()
        proj = self.tmp / "projs" / name
        proj.mkdir(parents=True)
        projects = json.loads((self.home / "projects.json").read_text())
        projects.append({"name": name, "path": str(proj), "root": kind, "kind": kind, "method": method, "lane": lane,
                         "phase": phase, "stage": stage, "language": "en", "created": "2026-01-01", "updated": "2026-01-01", **extra})
        (self.home / "projects.json").write_text(json.dumps(projects))
        return proj

    def entry(self, name="demo"):
        return next(p for p in self.ok("list") if p["name"] == name)

    def phase_of(self, name):
        return self.entry(name)["phase"]


class InitConfigRoots(Base):
    def test_init_idempotent(self):
        r = self.ok("init")
        self.assertEqual(sorted(r["created"]), ["config.json", "modules.json", "plugins.json", "projects.json"])
        (self.home / "config.json").write_text('{"language": "tr"}')
        r = self.ok("init")
        self.assertEqual(r["created"], [])
        self.assertEqual(json.loads((self.home / "config.json").read_text())["language"], "tr")

    def test_init_missing_defaults(self):
        with mock.patch.object(han, "DEFAULTS_DIR", self.tmp / "nope"):
            r = self.ok("init")
        self.assertEqual(sorted(r["created"]), ["modules.json", "projects.json"])
        self.assertEqual(len(r["missing_defaults"]), 2)

    def test_command_before_init_exits_2(self):
        self.assertEqual(self.run_han("list")[0], 2)

    def test_config_get_set(self):
        self.ok("init")
        self.assertEqual(self.ok("config", "get", "language"), "en")
        self.ok("config", "set", "language", "tr")
        self.assertEqual(self.ok("config", "get", "language"), "tr")
        self.ok("config", "set", "policies.work.git_email", "me@corp.example")
        self.assertEqual(self.ok("config", "get", "policies.work.git_email"), "me@corp.example")
        self.ok("config", "set", "policies.work.git_email", "null")
        self.assertIsNone(self.ok("config", "get", "policies.work.git_email"))
        self.ok("config", "set", "policies.personal.ai_attribution", "true")
        self.assertIs(self.ok("config", "get", "policies.personal.ai_attribution"), True)
        self.assertIn("policies", self.ok("config", "get"))

    def test_config_invalid(self):
        self.ok("init")
        self.assertEqual(self.run_han("config", "set", "language", "de")[0], 1)
        self.assertEqual(self.run_han("config", "set", "policies.work.nope", "x")[0], 1)
        self.assertEqual(self.run_han("config", "set", "policies.work.ai_attribution", "maybe")[0], 1)
        self.assertEqual(self.run_han("config", "set", "policies.work.git_email", "not-an-email")[0], 1)
        self.assertEqual(self.run_han("config", "get", "nope")[0], 1)

    def test_root_add_remove_list(self):
        self.ok("init")
        home_rel = self.tmp / "fakehome"
        home_rel.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(home_rel)}):
            r = self.ok("root", "add", "--id", "side", "--path", "~/side", "--kind", "personal", "--description", "Side")
        self.assertEqual(r["path"], str(home_rel / "side"))
        self.assertTrue((home_rel / "side").is_dir())
        ids = [x["id"] for x in self.ok("root", "list")]
        self.assertIn("side", ids)
        self.assertEqual(self.run_han("root", "add", "--id", "side", "--path", str(self.tmp / "x"), "--kind", "work")[0], 1)
        self.ok("root", "remove", "--id", "side")
        self.assertNotIn("side", [x["id"] for x in self.ok("root", "list")])
        self.assertEqual(self.run_han("root", "remove", "--id", "side")[0], 1)

    def test_root_invalid(self):
        self.ok("init")
        self.assertEqual(self.run_han("root", "add", "--id", "Bad_ID", "--path", str(self.tmp / "a"), "--kind", "work")[0], 1)
        self.assertEqual(self.run_han("root", "add", "--id", "ok", "--path", str(self.tmp / "a"), "--kind", "other")[0], 1)
        self.assertEqual(self.run_han("root", "add", "--id", "ok", "--path", str(self.tmp / "missing" / "a"), "--kind", "work")[0], 1)
        self.assertEqual(self.run_han("root", "add", "--id", "ok", "--kind", "work")[0], 2)

    def test_root_remove_with_projects_refused(self):
        self.make_project()
        self.assertEqual(self.run_han("root", "remove", "--id", "personal")[0], 1)


class NewProject(Base):
    def setUp(self):
        super().setUp()
        self.use_fake_method()

    def git_email(self, d):
        return subprocess.run(["git", "-C", str(d), "config", "--local", "user.email"], capture_output=True, text=True).stdout.strip()

    def test_default_method_and_lane(self):
        r = self.ok("new", "--name", "my-tool", "--root", "personal")
        proj = Path(r["path"])
        self.assertEqual(proj, self.roots / "p" / "my-tool")
        self.assertEqual((r["method"], r["lane"], r["phase"], r["stage"], r["language"], r["kind"]),
                         ("fake", "standard", "define", "draft", "en", "personal"))
        self.assertEqual(r["status_line"], "draft, 0/2 tasks done")
        self.assertEqual(r["next"], {"text": "Approve it", "command": "/han:idea"})
        self.assertEqual(r["docs"]["all"], ["han/fake.md", "han/decisions.md"])
        self.assertEqual((r["docs"]["decisions"], r["docs"]["context"]), ("han/decisions.md", r["docs"]["all"]))
        self.assertTrue((proj / "han" / "decisions.md").is_file())
        self.assertEqual(r["docs_dir"], str(proj / "han"))
        self.assertEqual(sorted(r["guides"]), ["build", "define", "idea"])
        self.assertIsNone(r["guides"]["build"])
        self.assertTrue(r["guides"]["idea"].endswith("guides/idea.md"))
        self.assertTrue((proj / "han" / "fake.md").is_file())
        self.assertTrue((proj / ".git").exists())
        head = subprocess.run(["git", "-C", str(proj), "symbolic-ref", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(head, "refs/heads/main")
        self.assertEqual(self.entry("my-tool")["next"], {"text": "Approve it", "command": "/han:idea"})

    def test_core_files_refer_to_the_docs_from_the_report(self):
        proj = Path(self.ok("new", "--name", "a", "--root", "work", "--language", "tr")["path"])
        text = (proj / "CLAUDE.md").read_text()
        self.assertIn("(tr, work)", text)
        self.assertIn("Method: fake, lane standard", text)
        self.assertIn("Docs: `han/fake.md`", text)
        self.assertTrue((proj / "README.md").is_file())
        self.assertNotIn("{{", text + (proj / "README.md").read_text())
        en = Path(self.ok("new", "--name", "b", "--root", "work")["path"])
        self.assertIn("How: han/fake.md", (en / "CLAUDE.md").read_text())
        self.assertIn("Decisions: han/decisions.md", (en / "CLAUDE.md").read_text())

    def test_method_and_lane_options(self):
        r = self.ok("new", "--name", "q", "--root", "personal", "--lane", "quick", "--method", "fake")
        self.assertEqual(r["lane"], "quick")
        self.assertEqual(self.run_han("new", "--name", "x", "--root", "personal", "--lane", "full")[0], 1)
        code, _, err = self.run_han("new", "--name", "y", "--root", "personal", "--method", "nope")
        self.assertEqual(code, 1)
        self.assertIn("not registered", err)
        self.assertFalse((self.roots / "p" / "y").exists())

    def test_default_method_follows_config(self):
        self.use_fake_method("other")
        self.assertEqual(self.ok("config", "get", "default_method"), "other")
        self.assertEqual(self.ok("new", "--name", "a", "--root", "personal")["method"], "other")
        self.assertEqual(self.run_han("config", "set", "default_method", "nope")[0], 1)
        self.assertEqual(self.ok("config", "get", "default_method"), "other")

    def test_language_defaults_from_config(self):
        self.ok("config", "set", "language", "tr")
        self.assertEqual(self.ok("new", "--name", "a", "--root", "personal")["language"], "tr")

    def test_git_email_policy(self):
        self.ok("config", "set", "policies.work.git_email", "me@corp.example")
        w = Path(self.ok("new", "--name", "w1", "--root", "work")["path"])
        p = Path(self.ok("new", "--name", "p1", "--root", "personal")["path"])
        self.assertEqual(self.git_email(w), "me@corp.example")
        self.assertEqual(self.git_email(p), "")

    def test_name_collision(self):
        self.ok("new", "--name", "dup", "--root", "personal")
        code, _, err = self.run_han("new", "--name", "dup", "--root", "work")
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)

    def test_non_empty_folder_refused(self):
        busy = self.roots / "p" / "busy"
        busy.mkdir(parents=True)
        (busy / "file.txt").write_text("x")
        self.assertEqual(self.run_han("new", "--name", "busy", "--root", "personal")[0], 1)
        self.assertEqual((busy / "file.txt").read_text(), "x")
        self.assertEqual(self.ok("list"), [])

    def test_empty_existing_folder_allowed(self):
        (self.roots / "p" / "empty").mkdir(parents=True)
        self.ok("new", "--name", "empty", "--root", "personal")

    def test_path_escape_refused(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (self.roots / "p").mkdir()
        os.symlink(outside, self.roots / "p" / "sneaky")
        self.assertEqual(self.run_han("new", "--name", "sneaky", "--root", "personal")[0], 1)
        self.assertEqual(list(outside.iterdir()), [])
        for bad in ("../evil", "a/b", "Bad", "-x", ""):
            self.assertEqual(self.run_han("new", f"--name={bad}", "--root", "personal")[0], 1, bad)

    def test_unknown_root_and_bad_options(self):
        self.assertEqual(self.run_han("new", "--name", "a", "--root", "nope")[0], 1)
        self.assertEqual(self.run_han("new", "--name", "a", "--root", "personal", "--language", "de")[0], 1)

    def test_missing_core_template_exits_2_and_creates_nothing(self):
        with mock.patch.object(han, "TEMPLATES_DIR", self.tmp / "none"):
            self.assertEqual(self.run_han("new", "--name", "a", "--root", "personal")[0], 2)
        self.assertFalse((self.roots / "p" / "a").exists())

    def test_scaffold_failure_cleans_up(self):
        with mock.patch.dict(os.environ, {"FAKE_MODE": "scaffold-fail"}):
            code, _, err = self.run_han("new", "--name", "a", "--root", "personal")
        self.assertEqual(code, 1)
        self.assertIn("no thanks", err)
        self.assertFalse((self.roots / "p" / "a").exists())
        self.assertEqual(self.ok("list"), [])

    def test_scaffold_failure_in_existing_empty_folder_leaves_it_empty(self):
        pre = self.roots / "p" / "pre"
        pre.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"FAKE_MODE": "scaffold-fail"}):
            self.assertEqual(self.run_han("new", "--name", "pre", "--root", "personal")[0], 1)
        self.assertEqual(list(pre.iterdir()), [])

    def test_scaffold_files_must_stay_inside_the_project(self):
        with mock.patch.dict(os.environ, {"FAKE_MODE": "escape"}):
            code, _, err = self.run_han("new", "--name", "a", "--root", "personal")
        self.assertEqual(code, 1)
        self.assertIn("invalid output", err)
        self.assertFalse((self.roots / "p" / "a").exists())

    def test_broken_module_output_is_refused(self):
        for mode, code in (("nowrite", 1), ("junk", 1), ("badreport", 1)):
            with mock.patch.dict(os.environ, {"FAKE_MODE": mode}):
                self.assertEqual(self.run_han("new", "--name", "a", "--root", "personal")[0], code, mode)
            self.assertFalse((self.roots / "p" / "a").exists(), mode)

    def test_disabled_or_missing_method_refused_for_new(self):
        self.ok("module", "remove", "--name", "fake")
        code, _, err = self.run_han("new", "--name", "a", "--root", "personal", "--method", "fake")
        self.assertEqual(code, 1)
        self.assertIn("not registered", err)

    def test_method_kinds_are_enforced(self):
        self.use_fake_method("workonly", kinds=["work"])
        self.assertEqual(self.run_han("new", "--name", "a", "--root", "personal", "--method", "workonly")[0], 1)
        self.ok("new", "--name", "b", "--root", "work", "--method", "workonly")

    def test_new_writes_gitignore_once(self):
        proj = Path(self.ok("new", "--name", "g", "--root", "personal")["path"])
        lines = (proj / ".gitignore").read_text().splitlines()
        for want in (".DS_Store", ".env", ".env.*", "*.pem", "*.key", "__pycache__/", "node_modules/", "build/", "dist/",
                     ".venv/", "han/runs/"):
            self.assertIn(want, lines)
        pre = self.roots / "p" / "h"
        pre.mkdir(parents=True)
        self.ok("new", "--name", "h", "--root", "personal")
        self.assertTrue((pre / ".gitignore").is_file())

    def test_new_without_git_exits_2_and_cleans_up(self):
        with mock.patch.object(han.subprocess, "run", side_effect=FileNotFoundError(2, "No such file", "git")):
            code, _, err = self.run_han("new", "--name", "a", "--root", "personal")
        self.assertEqual(code, 2)
        self.assertIn("git", err)
        self.assertFalse((self.roots / "p" / "a").exists())
        self.assertEqual(self.ok("list"), [])

    def test_scaffold_run_is_indexed_and_runs_folder_is_ignored(self):
        proj = Path(self.ok("new", "--name", "a", "--root", "personal")["path"])
        index = [json.loads(l) for l in (proj / "han" / "runs" / "index.jsonl").read_text().splitlines()]
        self.assertEqual([(i["slot"], i["action"], i["status"]) for i in index], [("define", "scaffold", "ok")])
        runs = [d.name for d in (proj / "han" / "runs").iterdir() if d.is_dir()]
        self.assertTrue(all((proj / "han" / "runs" / r / n / "input.json").is_file()
                            for r in runs for n in os.listdir(proj / "han" / "runs" / r)))


class ListWhereNext(Base):
    def test_default_method_is_spec_without_config_key(self):
        self.ok("init")
        (self.home / "config.json").write_text('{"language": "en"}')
        self.assertEqual(self.ok("config", "get", "default_method"), "spec")

    def test_list_shows_cached_stage_status_and_next(self):
        self.use_fake_method()
        self.ok("new", "--name", "a", "--root", "personal")
        e = self.entry("a")
        self.assertEqual((e["phase"], e["stage"], e["method"], e["status_line"]),
                         ("define", "draft", "fake", "draft, 0/2 tasks done"))
        self.assertEqual(e["next"], {"text": "Approve it", "command": "/han:idea"})

    def test_side_and_final_phases_override_next(self):
        self.make_project("a", phase="parked")
        self.make_project("b", phase="done")
        self.make_project("c", phase="dropped")
        nxt = {p["name"]: p["next"] for p in self.ok("list")}
        self.assertIn("--to resume", nxt["a"]["text"])
        self.assertIsNone(nxt["a"]["command"])
        self.assertIsNone(nxt["b"])
        self.assertIsNone(nxt["c"])

    def test_where(self):
        proj = self.make_project("demo")
        (proj / "src" / "deep").mkdir(parents=True)
        self.assertEqual(self.ok("where", "--cwd", str(proj / "src" / "deep"))["name"], "demo")
        self.assertEqual(self.ok("where", "--cwd", str(proj))["phase"], "define")
        self.assertIsNone(self.ok("where", "--cwd", str(self.tmp)))
        self.assertIsNone(self.ok("where", "--cwd", str(proj) + "-other"))

    def test_entries_from_before_methods_are_migrated_in_memory(self):
        self.init_with_roots()
        base = {"path": str(self.tmp / "x"), "root": "personal", "kind": "personal", "language": "en", "created": "a", "updated": "a"}
        old = [{**base, "name": "a", "lane": "full", "phase": "spec-approved"},
               {**base, "name": "b", "lane": "fast", "phase": "idea"},
               {**base, "name": "c", "lane": "full", "phase": "building"},
               {**base, "name": "d", "lane": "full", "phase": "parked"}]
        (self.home / "projects.json").write_text(json.dumps(old))
        got = {p["name"]: p for p in self.ok("list")}
        self.assertEqual([(got[n]["method"], got[n]["phase"], got[n].get("stage"), got[n]["lane"]) for n in "abcd"],
                         [("spec", "define", "spec-approved", "standard"), ("spec", "define", "idea", "fast"),
                          ("spec", "building", None, "standard"), ("spec", "parked", None, "standard")])
        self.assertEqual(json.loads((self.home / "projects.json").read_text())[0]["phase"], "spec-approved")


class Lifecycle(Base):
    def setUp(self):
        super().setUp()
        self.use_fake_method()
        self.ok("new", "--name", "demo", "--root", "personal")
        self.proj = self.roots / "p" / "demo"

    def phase(self, to, *extra, name="demo"):
        return self.run_han("phase", "--name", name, "--to", to, *extra)

    def tasks_done(self, *ids, undo=False):
        f = self.tmp / "actions.json"
        f.write_text(json.dumps([{"type": "task_reopen" if undo else "task_done", "id": i} for i in ids]))
        return self.ok("define", "update", "--name", "demo", "--file", str(f))

    def reach_building(self):
        self.ok("phase", "--name", "demo", "--to", "define:review")
        self.ok("phase", "--name", "demo", "--to", "define:approved", "--approved")
        return self.ok("phase", "--name", "demo", "--to", "building")

    def test_stage_moves_are_the_modules_and_need_approval_where_it_says(self):
        r = self.ok("phase", "--name", "demo", "--to", "define:review")
        self.assertEqual((r["phase"], r["stage"], r["updated"]), ("define", "review", "2026-01-02"))
        code, _, err = self.phase("define:approved")
        self.assertEqual(code, 1)
        self.assertIn("approval by the user is required", err)
        self.assertEqual(self.entry()["stage"], "review")
        r = self.ok("phase", "--name", "demo", "--to", "define:approved", "--approved")
        self.assertEqual((r["stage"], r["next"]), ("approved", {"text": "Run /han:build", "command": "/han:build"}))

    def test_cannot_skip_stages_or_name_unknown_ones(self):
        code, _, err = self.phase("define:approved", "--approved")
        self.assertEqual(code, 1)
        self.assertIn("skip review", err)
        self.assertEqual(self.entry()["stage"], "draft")
        code, _, err = self.phase("define:nope")
        self.assertEqual(code, 1)
        self.assertIn("stages: draft, review, approved", err)

    def test_building_needs_ready(self):
        code, _, err = self.phase("building")
        self.assertEqual(code, 1)
        self.assertIn("not ready", err)
        self.assertIn("not approved yet", err)
        self.assertEqual(self.phase_of("demo"), "define")
        r = self.reach_building()
        self.assertEqual((r["phase"], r["stage"]), ("building", "approved"))

    def test_done_needs_every_task_done(self):
        self.reach_building()
        code, _, err = self.phase("done")
        self.assertEqual(code, 1)
        self.assertIn("2 open task(s): T1, T2", err)
        self.tasks_done("T1")
        self.assertEqual(self.phase("done")[0], 1)
        self.tasks_done("T2")
        r = self.ok("phase", "--name", "demo", "--to", "done")
        self.assertEqual(r["phase"], "done")
        self.assertIsNone(self.entry()["next"])
        self.assertEqual(self.entry()["status_line"], "approved, 2/2 tasks done")

    def test_done_asks_the_module_gate_too(self):
        self.reach_building()
        self.tasks_done("T1", "T2")
        real = han.define_gate

        def refusing(p, mod, entry, to, approved):
            if to == "done":
                return {"ok": False, "errors": ["module says no"], "warnings": [], "stage": "approved"}
            return real(p, mod, entry, to, approved)

        with mock.patch.object(han, "define_gate", refusing):
            code, _, err = self.phase("done")
        self.assertEqual(code, 1)
        self.assertIn("module says no", err)
        self.assertEqual(self.phase_of("demo"), "building")

    def test_done_requires_building_first(self):
        self.ok("phase", "--name", "demo", "--to", "define:review")
        self.ok("phase", "--name", "demo", "--to", "define:approved", "--approved")
        self.tasks_done("T1", "T2")
        code, _, err = self.phase("done")
        self.assertEqual(code, 1)
        self.assertIn("set building first", err)

    def test_backward_from_building_into_define(self):
        self.reach_building()
        r = self.ok("phase", "--name", "demo", "--to", "define:draft")
        self.assertEqual((r["phase"], r["stage"]), ("define", "draft"))
        self.assertEqual(self.phase("building")[0], 1)

    def test_park_and_resume_restore_the_phase_left(self):
        self.reach_building()
        r = self.ok("phase", "--name", "demo", "--to", "parked")
        self.assertEqual(r["phase"], "parked")
        self.assertEqual(self.phase("parked")[0], 1)
        self.assertEqual(self.phase("building")[0], 1)
        self.assertEqual(self.phase("define:draft")[0], 1)
        r = self.ok("phase", "--name", "demo", "--to", "resume")
        self.assertEqual((r["phase"], r["stage"]), ("building", "approved"))
        self.assertNotIn("parked_from", r)
        self.assertEqual(self.phase("resume")[0], 1)

    def test_resume_a_project_parked_in_define(self):
        self.ok("phase", "--name", "demo", "--to", "parked")
        self.assertEqual(self.ok("phase", "--name", "demo", "--to", "resume")["phase"], "define")

    def test_dropped_and_done_are_final(self):
        self.ok("phase", "--name", "demo", "--to", "parked")
        self.ok("phase", "--name", "demo", "--to", "dropped")
        for to in ("resume", "parked", "dropped", "define:draft", "building", "done"):
            self.assertEqual(self.phase(to)[0], 1, to)
        self.make_project("fin", phase="done")
        self.assertEqual(self.phase("parked", name="fin")[0], 1)

    def test_side_phases_work_without_the_method_module(self):
        self.ok("module", "remove", "--name", "fake")
        self.ok("phase", "--name", "demo", "--to", "parked")
        self.ok("phase", "--name", "demo", "--to", "resume")
        self.ok("phase", "--name", "demo", "--to", "dropped")

    def test_invalid_targets_and_projects(self):
        for bad in ("weird", "define", "define:", "building:x", "idea", ""):
            self.assertEqual(self.phase(bad)[0], 1, bad)
        self.assertEqual(self.phase("parked", name="nope")[0], 1)
        self.assertEqual(self.phase("parked", name="../x")[0], 1)
        self.assertEqual(self.phase_of("demo"), "define")

    def test_project_alias_flag_still_works(self):
        self.ok("phase", "--project", "demo", "--to", "parked")

    def test_missing_method_module_refuses_with_hint(self):
        self.ok("module", "remove", "--name", "fake")
        code, _, err = self.phase("define:review")
        self.assertEqual(code, 3)
        self.assertIn("not registered", err)

    def test_module_failure_modes_are_not_a_pass(self):
        for mode, code in (("nowrite", 1), ("junk", 1), ("badreport", 1)):
            with mock.patch.dict(os.environ, {"FAKE_MODE": mode}):
                self.assertEqual(self.phase("define:review")[0], code, mode)
        self.assertEqual(self.entry()["stage"], "draft")

    def test_module_timeout_is_blocked(self):
        d = self.tmp / "mods" / "fake"
        m = json.loads((d / "han-module.json").read_text())
        m["slots"][0]["timeout_s"] = 1
        (d / "han-module.json").write_text(json.dumps(m))
        self.ok("module", "add", "--path", str(d))
        with mock.patch.dict(os.environ, {"FAKE_MODE": "sleep"}), mock.patch.object(han, "KILL_GRACE_S", 1):
            code, _, err = self.phase("define:review")
        self.assertEqual(code, 3)
        self.assertIn("timed out", err)

    def test_gate_runs_are_indexed_but_reports_are_not(self):
        self.ok("phase", "--name", "demo", "--to", "define:review")
        index = [json.loads(l) for l in (self.proj / "han" / "runs" / "index.jsonl").read_text().splitlines()]
        self.assertEqual([i["action"] for i in index], ["scaffold", "gate"])
        run = Path(index[1]["run_dir"])
        self.assertEqual(run.name, "define-gate")
        self.assertEqual(json.loads((run / "input.json").read_text())["to"], "review")
        self.assertTrue((run / "output.json").is_file())


class Check(Base):
    def setUp(self):
        super().setUp()
        self.use_fake_method()
        self.ok("new", "--name", "demo", "--root", "personal")

    def test_check_without_to_prints_the_report_gate(self):
        code, o, _ = self.run_han("check", "--name", "demo")
        r = json.loads(o)
        self.assertEqual(code, 1)
        self.assertEqual((r["ok"], r["to"], r["stage"], r["errors"], r["open_items"], r["open_tasks"]),
                         (False, None, "draft", ["not approved yet"], 2, 2))

    def test_check_to(self):
        code, o, _ = self.run_han("check", "--name", "demo", "--to", "approved")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(o)["errors"], ["approval by the user is required"])
        self.assertEqual(self.entry()["stage"], "draft")
        code, o, _ = self.run_han("check", "--name", "demo", "--to", "review")
        self.assertEqual((code, json.loads(o)["stage"]), (0, "review"))
        self.assertEqual(self.entry()["stage"], "review")

    def test_stage_is_a_deprecated_alias_of_to(self):
        code, o, e = self.run_han("check", "--name", "demo", "--stage", "review")
        self.assertEqual(code, 0)
        self.assertEqual((json.loads(o)["to"], json.loads(o)["stage"]), ("review", "review"))
        self.assertIn("deprecated", e)
        code, o, _ = self.run_han("check", "--name", "demo", "--stage", "build")
        self.assertEqual((code, json.loads(o)["to"]), (1, "build"))

    def test_to_wins_over_stage_and_project_flag_is_an_alias(self):
        code, o, _ = self.run_han("check", "--project", "demo", "--to", "review", "--stage", "build")
        self.assertEqual((code, json.loads(o)["to"]), (0, "review"))

    def test_invalid_project_name_and_unknown_project(self):
        self.assertEqual(self.run_han("check", "--name", "../x")[0], 1)
        self.assertEqual(self.run_han("check", "--name", "nope")[0], 1)


class DefineCommands(Base):
    def setUp(self):
        super().setUp()
        self.use_fake_method()
        self.ok("new", "--name", "demo", "--root", "personal")
        self.proj = self.roots / "p" / "demo"

    def update(self, actions):
        f = self.tmp / "actions.json"
        f.write_text(json.dumps(actions))
        return self.run_han("define", "update", "--name", "demo", "--file", str(f))

    def test_report_prints_and_caches(self):
        r = self.ok("define", "report", "--name", "demo")
        self.assertEqual((r["contract"], r["method"], r["stage"]), ("define-report/v1", "fake", "draft"))
        self.assertEqual(self.entry()["status_line"], "draft, 0/2 tasks done")

    def test_gate_wrapper_prints_result_and_mirrors_stage(self):
        code, o, _ = self.run_han("define", "gate", "--name", "demo", "--to", "approved")
        self.assertEqual((code, json.loads(o)["ok"]), (1, False))
        code, o, _ = self.run_han("define", "gate", "--name", "demo", "--to", "review")
        self.assertEqual((code, json.loads(o)["stage"]), (0, "review"))
        self.assertEqual(self.entry()["stage"], "review")
        code, o, _ = self.run_han("define", "gate", "--name", "demo", "--to", "approved", "--approved")
        self.assertEqual(code, 0)
        self.assertEqual(self.run_han("define", "gate", "--name", "demo")[0], 2)

    def test_update_applies_and_refreshes_the_cache(self):
        code, o, _ = self.update({"actions": [{"type": "task_done", "id": "T1"}, {"type": "decision", "text": "use X"},
                                              {"type": "note", "doc": "han/fake.md", "text": "hi"}]})
        self.assertEqual((code, json.loads(o)), (0, {"contract": "define-update-result/v1", "ok": True, "applied": 3, "errors": []}))
        self.assertEqual(self.entry()["status_line"], "draft, 1/2 tasks done")
        state = json.loads((self.proj / "han" / "fake.json").read_text())
        self.assertEqual((state["decisions"], state["notes"]), ([], [["han/fake.md", "hi"]]))
        self.assertIn("## 2026-01-02 - use X\nuse X\n", (self.proj / "han" / "decisions.md").read_text())
        index = [json.loads(l)["action"] for l in (self.proj / "han" / "runs" / "index.jsonl").read_text().splitlines()]
        self.assertEqual(index, ["scaffold", "update"])

    def test_update_errors_exit_1_and_bad_input_exit_1_or_2(self):
        code, o, _ = self.update([{"type": "task_done", "id": "T9"}])
        self.assertEqual((code, json.loads(o)["ok"]), (1, False))
        self.assertEqual(self.update([{"type": "nope"}])[0], 1)
        self.assertEqual(self.update({"x": 1})[0], 1)
        self.assertEqual(self.run_han("define", "update", "--name", "demo")[0], 2)
        self.assertEqual(self.run_han("define", "report")[0], 2)

    def test_guide_prints_the_method_guide(self):
        r = self.ok("define", "guide", "--name", "demo", "--which", "define")
        self.assertEqual((r["method"], r["which"], r["content"]), ("fake", "define", "Define guide of fake\n"))
        self.assertTrue(Path(r["path"]).is_absolute())
        self.assertEqual(self.ok("define", "guide", "--name", "demo")["content"], "Idea guide of fake\n")
        self.assertEqual(self.run_han("define", "guide", "--name", "demo", "--which", "x")[0], 2)

    def test_guide_missing_define_guide(self):
        self.use_fake_method("ideaonly", guides={"idea": "${MODULE_ROOT}/guides/idea.md"})
        self.ok("new", "--name", "io", "--root", "personal")
        code, o, _ = self.run_han("define", "guide", "--name", "io", "--which", "define")
        self.assertEqual((code, json.loads(o)["path"]), (1, None))

    def test_methods_lists_define_modules(self):
        rows = self.ok("define", "methods")
        self.assertEqual([(r["name"], r["builtin"], r["default"], r["lanes"], r["default_lane"]) for r in rows],
                         [("fake", False, True, ["standard", "quick"], "standard")])


class DefineManifest(Base):
    def add(self, mutate=None, name="fake"):
        d = write_fake_define(self.tmp / "mods", name)
        m = json.loads((d / "han-module.json").read_text())
        if mutate:
            mutate(m)
        (d / "han-module.json").write_text(json.dumps(m))
        self.ok("init")
        return self.run_han("module", "add", "--path", str(d))

    def bad(self, mutate, expect):
        code, _, err = self.add(mutate)
        self.assertEqual(code, 1, err)
        self.assertIn(expect, err)

    def test_valid_define_module_gets_defaults(self):
        code, o, e = self.add(lambda m: m["slots"][0].pop("lanes") and m["slots"][0].pop("default_lane"))
        self.assertEqual(code, 0, e)
        stored = json.loads((self.home / "modules.json").read_text())[0]["manifest"]["slots"][0]
        self.assertEqual((stored["lanes"], stored["default_lane"], stored["kinds"]), (["standard"], "standard", ["personal", "work"]))
        self.assertEqual(json.loads(o)["slots"][0]["slot"], "define")

    def test_default_timeout_for_define_is_short(self):
        self.add(lambda m: m["slots"][0].pop("timeout_s"))
        self.assertEqual(json.loads((self.home / "modules.json").read_text())[0]["manifest"]["slots"][0]["timeout_s"], 60)

    def test_invalid_define_entries(self):
        self.bad(lambda m: m["slots"][0].update(platforms=["android"]), "platforms must be absent")
        self.bad(lambda m: m["slots"][0]["entry"]["argv"].append("{other}"), "unknown placeholder {other}")
        self.bad(lambda m: m["slots"][0].update(guides={"define": "${MODULE_ROOT}/guides/define.md"}), "guides must be an object")
        self.bad(lambda m: m["slots"][0].update(guides={"idea": "guides/idea.md"}), "guides.idea must start with")
        self.bad(lambda m: m["slots"][0].update(guides={"idea": "${MODULE_ROOT}/../x.md"}), "plain path inside the module root")
        self.bad(lambda m: m["slots"][0].update(guides={"idea": "${MODULE_ROOT}/guides/idea.md", "other": "${MODULE_ROOT}/a"}),
                 "unknown key 'other'")
        self.bad(lambda m: m["slots"][0].update(guides={"idea": "${MODULE_ROOT}/guides/nope.md"}), "not found")
        self.bad(lambda m: m["slots"][0].update(lanes=[]), "lanes must be")
        self.bad(lambda m: m["slots"][0].update(lanes=["a", "a"]), "lanes must be")
        self.bad(lambda m: m["slots"][0].update(lanes=["Bad Lane"]), "lanes must be")
        self.bad(lambda m: m["slots"][0].update(default_lane="other"), "default_lane must be one of lanes")
        self.bad(lambda m: m["slots"].append(dict(m["slots"][0])), "slot define is already declared")

    def test_define_only_keys_are_unknown_on_other_slots(self):
        def mutate(m):
            m["slots"][0].update(slot="build.verify", platforms=["android"])
        self.bad(mutate, "unknown key 'guides'")

    def test_define_placeholders_are_invalid_outside_define(self):
        def mutate(m):
            s = m["slots"][0]
            for k in ("guides", "lanes", "default_lane"):
                s.pop(k)
            s.update(slot="build.verify", platforms=["android"])
        self.bad(mutate, "unknown placeholder {action}")

    def test_guide_symlink_escaping_the_module_is_refused(self):
        d = write_fake_define(self.tmp / "mods", "fake")
        secret = self.tmp / "secret.md"
        secret.write_text("x")
        (d / "guides" / "idea.md").unlink()
        os.symlink(secret, d / "guides" / "idea.md")
        self.ok("init")
        code, _, err = self.run_han("module", "add", "--path", str(d))
        self.assertEqual(code, 1)
        self.assertIn("outside the module root", err)

    def test_module_check_flags_a_removed_guide(self):
        self.add()
        self.assertEqual(self.run_han("module", "check", "--name", "fake")[0], 0)
        (self.tmp / "mods" / "fake" / "guides" / "idea.md").unlink()
        code, o, _ = self.run_han("module", "check", "--name", "fake")
        self.assertEqual(code, 1)
        self.assertTrue(any("not found" in e for e in json.loads(o)["errors"]))

    def test_define_cannot_be_selected_or_run_as_a_build_slot(self):
        self.add()
        self.make_project("a")
        self.assertEqual(self.run_han("module", "select", "--project", "a", "--slot", "define")[0], 1)
        self.assertEqual(self.run_han("module", "run", "--project", "a", "--slot", "define", "--platform", "cli")[0], 1)
        self.assertEqual(self.run_han("module", "prefer", "--project", "a", "--slot", "define", "--name", "fake")[0], 1)


class DefineContracts(Base):
    P = "/abs/project"
    SAMPLES = {
        "define-scaffold/v1": {"contract": "define-scaffold/v1", "project": P, "name": "demo", "language": "en",
                                "lane": "standard", "kind": "personal"},
        "define-scaffold-result/v1": {"contract": "define-scaffold-result/v1", "status": "ok", "files": ["han/a.md"],
                                      "stage": "idea", "lane": "standard", "summary": "ok"},
        "define-report-request/v1": {"contract": "define-report-request/v1", "project": P},
        "define-report/v1": {
            "contract": "define-report/v1", "method": "spec", "stage": "spec-approved", "stages": ["idea", "spec-approved"],
            "lane": "standard", "ready": True,
            "gate": {"ok": True, "errors": [], "warnings": [], "open_items": 0},
            "requirements": [{"id": "R1", "title": "t", "acceptance": [{"id": "R1.1", "text": "WHEN a THEN b"}]}],
            "tasks": [{"id": "T1", "text": "x", "parallel": True, "refs": ["R1"], "done": False, "owns": ["src/x.py"]}],
            "docs": {"how": "han/plan.md", "decisions": "han/decisions.md", "all": ["han/plan.md", "han/decisions.md"]},
            "next": {"text": "Run /han:build", "command": "/han:build"}, "status_line": "spec approved, 0/1 tasks done"},
        "define-gate/v1": {"contract": "define-gate/v1", "project": P, "to": "build", "approved_by_user": False},
        "define-gate-result/v1": {"contract": "define-gate-result/v1", "ok": False, "errors": ["e"], "warnings": [], "stage": "idea"},
        "define-update/v1": {"contract": "define-update/v1", "project": P, "actions": [
            {"type": "task_done", "id": "T1"}, {"type": "task_reopen", "id": "T1"}, {"type": "decision", "text": "d"},
            {"type": "note", "doc": "han/a.md", "text": "n"}]},
        "define-update-result/v1": {"contract": "define-update-result/v1", "ok": True, "applied": 4, "errors": []},
    }

    def validate(self, name, obj):
        f = self.tmp / "c.json"
        f.write_text(json.dumps(obj))
        code, o, _ = self.run_han("contract", "validate", "--contract", name, "--file", str(f))
        return code, json.loads(o)

    def mutated(self, name, mutate):
        obj = json.loads(json.dumps(self.SAMPLES[name]))
        mutate(obj)
        return obj

    def test_valid_samples(self):
        for name, obj in self.SAMPLES.items():
            code, res = self.validate(name, obj)
            self.assertEqual((code, res["errors"]), (0, []), name)

    def test_all_define_contracts_are_known(self):
        self.assertEqual(sorted(self.SAMPLES), sorted(c for c in han.CONTRACTS if c.startswith("define-")))

    def expect(self, name, mutate, fragment):
        code, res = self.validate(name, self.mutated(name, mutate))
        self.assertEqual(code, 1, fragment)
        self.assertTrue(any(fragment in e for e in res["errors"]), (fragment, res["errors"]))

    def test_invalid_scaffold_pair(self):
        n = "define-scaffold/v1"
        self.expect(n, lambda o: o.update(project="rel"), "project")
        self.expect(n, lambda o: o.update(name="Bad"), "name")
        self.expect(n, lambda o: o.update(language="de"), "language")
        self.expect(n, lambda o: o.update(lane=""), "lane")
        self.expect(n, lambda o: o.update(kind="team"), "kind")
        self.expect(n, lambda o: o.update(contract="x/v1"), "contract must be")
        r = "define-scaffold-result/v1"
        self.expect(r, lambda o: o.update(status="pass"), "status")
        self.expect(r, lambda o: o.update(files=["/etc/passwd"]), "files[0]")
        self.expect(r, lambda o: o.update(files=["../x"]), "files[0]")
        self.expect(r, lambda o: o.update(files="a"), "files")
        self.expect(r, lambda o: o.update(stage=""), "stage")
        self.expect(r, lambda o: o.pop("summary"), "summary")

    def test_scaffold_result_files_must_exist_when_a_project_is_known(self):
        obj = self.SAMPLES["define-scaffold-result/v1"]
        self.assertEqual(han.validate_contract("define-scaffold-result/v1", obj, project=str(self.tmp)),
                         ["files[0] does not exist"])
        (self.tmp / "han").mkdir()
        (self.tmp / "han" / "a.md").write_text("x")
        self.assertEqual(han.validate_contract("define-scaffold-result/v1", obj, project=str(self.tmp)), [])
        os.symlink(self.tmp.parent, self.tmp / "link")
        obj2 = {**obj, "files": ["link/anything"]}
        self.assertTrue(han.validate_contract("define-scaffold-result/v1", obj2, project=str(self.tmp)))

    def test_invalid_report(self):
        n = "define-report/v1"
        self.expect(n, lambda o: o.update(stage="nope"), "stage must be one of stages")
        self.expect(n, lambda o: o.update(stages=[]), "stages")
        self.expect(n, lambda o: o.update(ready="yes"), "ready")
        self.expect(n, lambda o: o["gate"].update(ok=None), "gate.ok")
        self.expect(n, lambda o: o["gate"].update(errors="x"), "gate.errors")
        self.expect(n, lambda o: o["gate"].update(open_items=-1), "gate.open_items")
        self.expect(n, lambda o: o.update(requirements=[]), "ready needs at least one requirement")
        self.expect(n, lambda o: o["requirements"][0].update(acceptance=[]), "acceptance")
        self.expect(n, lambda o: o["requirements"][0]["acceptance"][0].pop("id"), "acceptance[0]")
        self.expect(n, lambda o: o["requirements"].append(dict(o["requirements"][0])), "duplicate id R1")
        self.expect(n, lambda o: o["gate"].update(ok=False, errors=["e"]), "ready cannot be true")
        self.expect(n, lambda o: o["tasks"][0].update(done="no"), "tasks[0].done")
        self.expect(n, lambda o: o["tasks"][0].update(owns="x"), "tasks[0].owns")
        self.expect(n, lambda o: o["tasks"].append(dict(o["tasks"][0])), "duplicate id T1")
        self.expect(n, lambda o: o["docs"].update(how="/abs/plan.md"), "docs.how")
        self.expect(n, lambda o: o["docs"].update(decisions="../x.md"), "docs.decisions")
        self.expect(n, lambda o: o["docs"].update(all=["han/../../x"]), "docs.all[0]")
        self.expect(n, lambda o: o.update(next={"command": "/x"}), "next")
        self.expect(n, lambda o: o.pop("status_line"), "status_line")
        self.expect(n, lambda o: o.pop("method"), "method")

    def test_report_with_no_requirements_is_fine_when_not_ready(self):
        obj = self.mutated("define-report/v1", lambda o: o.update(ready=False, requirements=[], next=None,
                                                                   docs={"how": None, "decisions": None, "all": []}))
        self.assertEqual(han.validate_contract("define-report/v1", obj), [])

    def test_invalid_gate_and_update_pairs(self):
        self.expect("define-gate/v1", lambda o: o.update(to=""), "to")
        self.expect("define-gate/v1", lambda o: o.update(approved_by_user="yes"), "approved_by_user")
        self.expect("define-gate-result/v1", lambda o: o.update(errors=[]), "ok false needs")
        self.expect("define-gate-result/v1", lambda o: o.update(stage=""), "stage")
        self.expect("define-gate-result/v1", lambda o: o.update(ok="no"), "ok")
        self.expect("define-update/v1", lambda o: o.update(actions="x"), "actions")
        self.expect("define-update/v1", lambda o: o["actions"].append({"type": "wipe"}), "actions[4].type")
        self.expect("define-update/v1", lambda o: o["actions"][0].pop("id"), "actions[0].id")
        self.expect("define-update/v1", lambda o: o["actions"][2].update(text=" "), "actions[2].text")
        self.expect("define-update/v1", lambda o: o["actions"][3].update(doc="/abs"), "actions[3].doc")
        self.expect("define-update-result/v1", lambda o: o.update(applied=-1), "applied")
        self.expect("define-update-result/v1", lambda o: o.update(ok=False), "ok false needs")


class BuiltIns(Base):
    def setUp(self):
        super().setUp()
        self.builtin = self.tmp / "builtins"
        self.builtin.mkdir()
        write_fake_define(self.builtin, "fake")
        p = mock.patch.object(han, "BUILTIN_MODULES_DIR", self.builtin)
        p.start()
        self.addCleanup(p.stop)
        self.init_with_roots()

    def test_registered_automatically_and_marked_builtin(self):
        rows = self.ok("module", "list")
        self.assertEqual([(r["name"], r["builtin"], r["disabled"], r["stale"]) for r in rows], [("fake", True, False, False)])
        self.assertEqual(rows[0]["root"], str((self.builtin / "fake").resolve()))
        self.assertEqual(rows[0]["slots"][0]["lanes"], ["standard", "quick"])
        self.assertEqual((self.home / "modules.json").read_text().strip(), "[]")
        self.assertTrue(self.ok("module", "check", "--name", "fake")["valid"])

    def test_new_uses_a_builtin_without_registration(self):
        self.ok("config", "set", "default_method", "fake")
        r = self.ok("new", "--name", "a", "--root", "personal")
        self.assertEqual(r["method"], "fake")
        self.assertEqual(self.ok("define", "methods")[0]["builtin"], True)

    def test_user_module_with_a_builtin_name_is_refused(self):
        d = write_fake_define(self.tmp / "mods", "fake")
        code, _, err = self.run_han("module", "add", "--path", str(d))
        self.assertEqual(code, 1)
        self.assertIn("built-in", err)

    def test_clashing_registry_entry_is_reported(self):
        d = write_fake_define(self.tmp / "mods", "fake")
        entry = {"name": "fake", "version": "0.1.0", "summary": "x", "root": str(d),
                 "manifest": han.with_defaults(json.loads((d / "han-module.json").read_text()))}
        (self.home / "modules.json").write_text(json.dumps([entry]))
        code, _, err = self.run_han("module", "list")
        self.assertEqual(code, 2)
        self.assertIn("clashes with the built-in", err)

    def test_builtin_cannot_be_removed(self):
        code, _, err = self.run_han("module", "remove", "--name", "fake")
        self.assertEqual(code, 1)
        self.assertIn("module disable", err)

    def test_registry_entry_shadowing_a_builtin_can_be_removed(self):
        d = write_fake_define(self.tmp / "mods", "fake")
        entry = {"name": "fake", "version": "0.1.0", "summary": "x", "root": str(d),
                 "manifest": han.with_defaults(json.loads((d / "han-module.json").read_text()))}
        (self.home / "modules.json").write_text(json.dumps([entry]))
        self.assertEqual(self.run_han("module", "list")[0], 2)
        self.assertEqual(self.ok("module", "remove", "--name", "fake"), {"ok": True, "removed": "fake"})
        self.assertEqual((self.home / "modules.json").read_text().strip(), "[]")
        self.assertEqual([r["name"] for r in self.ok("module", "list")], ["fake"])
        code, _, err = self.run_han("module", "remove", "--name", "fake")
        self.assertEqual(code, 1)
        self.assertIn("built-in", err)

    def test_disable_and_enable(self):
        self.ok("new", "--name", "old", "--root", "personal", "--method", "fake")
        r = self.ok("module", "disable", "--name", "fake")
        self.assertEqual((r["ok"], r["disabled"]), (True, True))
        self.assertTrue(self.ok("module", "list")[0]["disabled"])
        self.assertEqual(self.ok("config", "get", "disabled_modules"), ["fake"])
        code, _, err = self.run_han("new", "--name", "a", "--root", "personal", "--method", "fake")
        self.assertEqual(code, 1)
        self.assertIn("module enable --name fake", err)
        self.assertFalse((self.roots / "p" / "a").exists())
        code, _, err = self.run_han("phase", "--name", "old", "--to", "define:review")
        self.assertEqual(code, 3)
        self.assertIn("disabled", err)
        self.assertIn("module enable", err)
        self.assertEqual(self.run_han("check", "--name", "old")[0], 3)
        self.ok("phase", "--name", "old", "--to", "parked")
        self.assertTrue(self.ok("define", "methods")[0]["disabled"])
        self.ok("module", "enable", "--name", "fake")
        self.assertFalse(self.ok("module", "list")[0]["disabled"])
        self.ok("phase", "--name", "old", "--to", "resume")
        self.ok("phase", "--name", "old", "--to", "define:review")

    def test_only_builtins_can_be_disabled(self):
        d = write_fake_define(self.tmp / "mods", "mine")
        self.ok("module", "add", "--path", str(d))
        self.assertEqual(self.run_han("module", "disable", "--name", "mine")[0], 1)
        self.assertEqual(self.run_han("module", "disable", "--name", "nope")[0], 1)
        self.assertEqual(self.run_han("module", "disable")[0], 2)

    def test_the_default_method_cannot_be_disabled(self):
        self.ok("config", "set", "default_method", "fake")
        code, _, err = self.run_han("module", "disable", "--name", "fake")
        self.assertEqual(code, 1)
        self.assertIn("config set default_method", err)
        self.assertEqual(self.ok("config", "get", "disabled_modules"), [])

    def test_default_method_cannot_be_a_disabled_builtin(self):
        self.ok("module", "disable", "--name", "fake")
        self.assertEqual(self.run_han("config", "set", "default_method", "fake")[0], 1)

    def test_invalid_builtin_fails_loudly_on_every_load(self):
        (self.builtin / "fake" / "han-module.json").write_text(json.dumps({"schema": 9}))
        code, _, err = self.run_han("module", "list")
        self.assertEqual(code, 2)
        self.assertIn("built-in module fake is invalid", err)
        (self.builtin / "fake" / "han-module.json").write_text(json.dumps(fake_define_manifest()))
        (self.builtin / "fake" / "guides" / "idea.md").unlink()
        self.assertEqual(self.run_han("module", "list")[0], 2)

    def test_builtin_modules_dir_without_manifests_is_ignored(self):
        (self.builtin / "junk").mkdir()
        (self.builtin / "afile").write_text("x")
        self.assertEqual([r["name"] for r in self.ok("module", "list")], ["fake"])

    def test_real_builtins_ship_with_the_plugin(self):
        with mock.patch.object(han, "BUILTIN_MODULES_DIR", REPO / "modules"):
            rows = self.ok("module", "list")
            names = [r["name"] for r in rows]
            self.assertIn("spec", names)
            spec = next(r for r in rows if r["name"] == "spec")
            self.assertTrue(spec["builtin"])
            self.assertEqual((spec["slots"][0]["lanes"], spec["slots"][0]["default_lane"]), (["standard", "fast"], "standard"))
            self.assertTrue(all(r["builtin"] and not r["disabled"] and not r["stale"] for r in rows))
            methods = {m["name"]: m for m in self.ok("define", "methods")}
            self.assertTrue(methods["spec"]["default"])
            self.assertTrue(all(m["guides"]["idea"] for m in methods.values()))


class NoMethodVocabulary(unittest.TestCase):
    FORBIDDEN = ("brief.md", "spec.md", "tasks.md", "[QUESTION]", "WHEN", "### R", "- [ ] T")

    def test_the_core_knows_no_method(self):
        text = (Path(han.__file__)).read_text(encoding="utf-8")
        found = [w for w in self.FORBIDDEN if w in text]
        self.assertEqual(found, [], "method vocabulary in tools/han.py")
        for word in ("plan.md", "Success signal", "THEN"):
            self.assertNotIn(word, text, word)


class Plugins(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(han, "BUILTIN_MODULES_DIR", REPO / "modules")
        p.start()
        self.addCleanup(p.stop)

    def entry(self, **over):
        e = {"name": "example", "command": "/example:run", "summary": "Does a thing.", "stages": ["idea", "build"],
             "use_when": "when X", "avoid_when": "when Y", "kinds": ["personal", "work"], "cost": "low"}
        e.update(over)
        return e

    def add(self, entry):
        f = self.tmp / "plugin.json"
        f.write_text(json.dumps(entry))
        return self.run_han("plugin", "add", "--file", str(f))

    def test_add_list_replace_remove(self):
        self.ok("init")
        code, o, _ = self.add(self.entry())
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(o)["added"], "2026-01-02")
        self.assertEqual(self.add(self.entry(summary="New."))[0], 0)
        plugins = self.ok("plugin", "list")
        self.assertEqual([(p["name"], p["summary"]) for p in plugins], [("example", "New.")])
        self.ok("plugin", "remove", "--name", "example")
        self.assertEqual(self.ok("plugin", "list"), [])
        self.assertEqual(self.run_han("plugin", "remove", "--name", "example")[0], 1)

    def test_invalid_entries(self):
        self.ok("init")
        for bad in (self.entry(command="example:run"), self.entry(command="/Example"), self.entry(command="/a:b:c"),
                    self.entry(stages=["deploy"]), self.entry(stages=[]), self.entry(kinds=["team"]),
                    self.entry(name="Bad Name"), self.entry(cost="free"), self.entry(summary="")):
            self.assertEqual(self.add(bad)[0], 1, bad)
        self.assertEqual(self.ok("plugin", "list"), [])

    def test_bare_command_ok_and_bad_file(self):
        self.ok("init")
        self.assertEqual(self.add(self.entry(command="/solo"))[0], 0)
        self.assertEqual(self.run_han("plugin", "add", "--file", str(self.tmp / "missing.json"))[0], 1)
        (self.tmp / "list.json").write_text("[]")
        self.assertEqual(self.run_han("plugin", "add", "--file", str(self.tmp / "list.json"))[0], 1)


class Context(Base):
    def ctx(self, cwd=None):
        code, o, _ = self.run_han("context", "--cwd", str(cwd or self.tmp))
        self.assertEqual(code, 0)
        return o

    def add_plugin(self, name, kinds=("personal", "work"), **over):
        e = {"name": name, "command": f"/{name}:run", "summary": "s", "stages": ["build"], "use_when": "u",
             "avoid_when": "a", "kinds": list(kinds), "cost": "low"}
        e.update(over)
        f = self.tmp / f"{name}.json"
        f.write_text(json.dumps(e))
        self.ok("plugin", "add", "--file", str(f))

    def test_nothing_prints_nothing(self):
        self.init_with_roots()
        self.ok("config", "set", "intent_guide", "false")
        self.assertEqual(self.ctx(), "")

    def test_no_data_home_prints_nothing_exit_0(self):
        self.assertEqual(self.ctx(), "")

    def test_inside_project(self):
        proj = self.make_project(stage="review", status_line="review, 1/2 tasks done",
                                 next={"text": "Approve it", "command": "/han:idea"})
        out = self.ctx(proj)
        self.assertIn("demo", out)
        self.assertIn("personal", out)
        self.assertIn("fake method", out)
        self.assertIn("standard lane", out)
        self.assertIn("phase define, stage review", out)
        self.assertIn("status: review, 1/2 tasks done", out)
        self.assertIn("next: Approve it", out)

    def test_inside_parked_and_done_projects(self):
        parked = self.make_project("pk", phase="parked")
        self.assertIn("phase parked", self.ctx(parked))
        self.assertIn("--to resume", self.ctx(parked))
        done = self.make_project("dn", phase="done", next={"text": "stale", "command": None})
        self.assertIn("next: none", self.ctx(done))

    def test_context_never_runs_the_method_module(self):
        proj = self.make_project(method="not-registered")
        with mock.patch.object(han, "run_define", side_effect=AssertionError("ran a module")):
            self.assertIn("not-registered method", self.ctx(proj))

    def test_outside_with_plugins(self):
        self.init_with_roots()
        self.add_plugin("alpha")
        out = self.ctx()
        self.assertIn("- /alpha:run — build — use when u; avoid when a; kinds personal,work; cost low", out)
        self.assertNotIn("Han project:", out)

    def test_kind_filtering_inside_project(self):
        proj = self.make_project(kind="work")
        self.add_plugin("both")
        self.add_plugin("onlypersonal", kinds=("personal",))
        out = self.ctx(proj)
        self.assertIn("/both:run", out)
        self.assertNotIn("/onlypersonal:run", out)
        self.assertIn("/onlypersonal:run", self.ctx(self.tmp))

    def test_truncation(self):
        self.init_with_roots()
        self.ok("config", "set", "intent_guide", "false")
        for i in range(40):
            self.add_plugin(f"plug{i:02d}", use_when="x" * 150, avoid_when="y" * 100)
        out = self.ctx()
        self.assertLessEqual(len(out), 2000)
        self.assertRegex(out, r"… \d+ more")

    def test_broken_config_exit_0(self):
        self.init_with_roots()
        self.ok("config", "set", "intent_guide", "false")
        (self.home / "projects.json").write_text("{not json")
        (self.home / "plugins.json").write_text("{not json")
        code, out, err = self.run_han("context", "--cwd", str(self.tmp))
        self.assertEqual((code, out.strip()), (0, ""))
        self.assertTrue(err)

    def test_broken_projects_keeps_plugins(self):
        self.init_with_roots()
        self.add_plugin("alpha")
        (self.home / "projects.json").write_text("garbage")
        code, out, _ = self.run_han("context", "--cwd", str(self.tmp))
        self.assertEqual(code, 0)
        self.assertIn("/alpha:run", out)


class IntentGuide(Base):
    HEAD = "Han: how to work in this session."

    def ctx(self, cwd=None):
        code, o, _ = self.run_han("context", "--cwd", str(cwd or self.tmp))
        self.assertEqual(code, 0)
        return o

    def test_shown_in_an_unknown_folder_and_can_be_switched_off(self):
        self.init_with_roots()
        out = self.ctx()
        self.assertTrue(out.startswith(self.HEAD), out)
        self.assertNotIn("Default routes", out)
        self.ok("config", "set", "intent_guide", "false")
        self.assertEqual(self.ctx(), "")
        self.assertEqual(self.run_han("config", "set", "intent_guide", "maybe")[0], 1)

    def test_shown_with_a_config_from_an_older_version(self):
        self.init_with_roots()
        f = self.home / "config.json"
        cfg = json.loads(f.read_text())
        cfg.pop("intent_guide", None)
        cfg.pop("routes", None)
        f.write_text(json.dumps(cfg))
        self.assertIn(self.HEAD, self.ctx())
        self.ok("config", "set", "routes.research", "/x:explore")
        self.assertIn("Default routes: research → /x:explore", self.ctx())

    def test_comes_after_the_project_line(self):
        out = self.ctx(self.make_project())
        self.assertTrue(out.startswith("Han project: demo"), out)
        self.assertIn(self.HEAD, out)

    def test_place_route_wins_over_the_default(self):
        self.init_with_roots()
        self.ok("config", "set", "routes.research", "/x:explore")
        self.ok("config", "set", "routes.learn", "/x:learn")
        place = self.tmp / "place"
        place.mkdir()
        self.ok("place", "add", "--id", "pl", "--path", str(place), "--domain", "work", "--route", "research=/y:dig")
        out = self.ctx(place)
        self.assertIn("Default routes: learn → /x:learn", out)
        self.assertIn("research → /y:dig", out)
        self.assertNotIn("/x:explore", out)
        self.assertIn("/x:explore", self.ctx())

    def test_routes_are_validated_and_removed_with_null(self):
        self.init_with_roots()
        for key, value in (("routes.Bad Job", "x"), ("routes.ok", " "), ("routes.ok", "x" * 201), ("routes", "x")):
            self.assertNotEqual(self.run_han("config", "set", key, value)[0], 0, (key, value[:10]))
        self.ok("config", "set", "routes.research", "/x:explore")
        self.ok("config", "set", "routes.research", "null")
        self.assertEqual(self.ok("config", "get", "routes"), {})

    def test_survives_broken_places_and_routes(self):
        self.init_with_roots()
        self.ok("config", "set", "routes.research", "/x:explore")
        (self.home / "places.json").write_text("{not json")
        self.assertIn("/x:explore", self.ctx())
        f = self.home / "config.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "routes": ["bad"]}))
        self.assertIn(self.HEAD, self.ctx())

    def test_total_stays_within_the_budget(self):
        self.init_with_roots()
        for i in range(30):
            self.ok("config", "set", f"routes.job{i:02d}", "z" * 200)
        notes = self.home / "memory" / "common"
        notes.mkdir(parents=True)
        for i in range(120):
            (notes / f"n{i:03d}.md").write_text(f"---\nname: note {i}\ndescription: {'d' * 150}\ntype: fact\nscope: common\n"
                                                f"domain: common\ntrust: user\n---\n\nbody\n")
        out = self.ctx()
        self.assertIn("more notes not shown", out)
        self.assertLessEqual(len(out.rstrip("\n")), 8000)

    def test_guide_names_only_han_commands(self):
        self.assertEqual(set(re.findall(r"/([a-z-]+):", han.INTENT_GUIDE)), {"han"})


class Fixes(Base):
    # 1
    # 2
    def test_root_add_file_path_is_validation_error(self):
        self.ok("init")
        f = self.tmp / "afile"
        f.write_text("x")
        code, _, err = self.run_han("root", "add", "--id", "r", "--path", str(f), "--kind", "work")
        self.assertEqual(code, 1)
        self.assertIn("not a directory", err)
        self.assertNotIn("Traceback", err)

    def test_root_add_normalises_path(self):
        self.ok("init")
        r = self.ok("root", "add", "--id", "r", "--path", str(self.tmp) + "/./sub/../nrm//", "--kind", "work")
        self.assertEqual(r["path"], str(self.tmp / "nrm"))

    def test_oserror_exits_2(self):
        self.ok("init")
        with mock.patch.object(han, "write_json", side_effect=PermissionError("denied")):
            code, _, err = self.run_han("root", "add", "--id", "r", "--path", str(self.tmp / "z"), "--kind", "work")
        self.assertEqual((code, "denied" in err), (2, True))

    # 3
    # 4
    def test_plugin_field_length_limits(self):
        self.ok("init")
        base = {"name": "e", "command": "/e:r", "summary": "s", "stages": ["build"], "kinds": ["work"]}
        for key in ("summary", "use_when", "avoid_when"):
            for n, want in ((160, 0), (161, 1)):
                f = self.tmp / "p.json"
                f.write_text(json.dumps({**base, key: "x" * n}))
                self.assertEqual(self.run_han("plugin", "add", "--file", str(f))[0], want, (key, n))

    def test_context_clips_fields_individually(self):
        self.init_with_roots()
        long = "w" * 400
        (self.home / "plugins.json").write_text(json.dumps([
            {"name": "a", "command": "/a:run", "summary": "s", "stages": ["idea", "build"], "use_when": long,
             "avoid_when": long, "kinds": ["personal", "work"], "cost": "high"}]))
        code, out, _ = self.run_han("context", "--cwd", str(self.tmp))
        line = [l for l in out.splitlines() if l.startswith("- /a:run")][0]
        self.assertIn("idea,build", line)
        self.assertTrue(line.endswith("kinds personal,work; cost high"), line)
        self.assertIn("avoid when", line)
        self.assertLess(len(line), 400)

    # 5
    def test_context_silent_when_data_missing(self):
        code, out, err = self.run_han("context", "--cwd", str(self.tmp))
        self.assertEqual((code, out, err), (0, "", ""))
        self.init_with_roots()
        self.ok("config", "set", "intent_guide", "false")
        (self.home / "plugins.json").unlink()
        (self.home / "projects.json").unlink()
        code, out, err = self.run_han("context", "--cwd", str(self.tmp))
        self.assertEqual((code, out, err), (0, "", ""))

    def test_context_bad_flags_exit_0(self):
        for argv in (["context", "--nope"], ["context", "--cwd"], ["context", "extra"]):
            code, out, err = self.run_han(*argv)
            self.assertEqual((code, out, err), (0, "", ""), argv)
        self.assertEqual(self.run_han("list", "--nope")[0], 2)

    # 6
    # 7
SPEC_FIX = REPO / "modules" / "spec" / "tests" / "fixtures" / "docs"


class EndToEndSpec(Base):
    """The real built-in spec module through the core, with the real core templates."""

    def setUp(self):
        super().setUp()
        for name, val in (("BUILTIN_MODULES_DIR", REPO / "modules"), ("TEMPLATES_DIR", REPO / "templates"),
                          ("DEFAULTS_DIR", REPO / "defaults")):
            p = mock.patch.object(han, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.init_with_roots()

    def fill(self, proj, lang="en"):
        for f in ("brief", "spec", "plan", "tasks"):
            text = (SPEC_FIX / lang / f"{f}.md").read_text(encoding="utf-8").replace("Status: approved", "Status: draft")
            (proj / "han" / f"{f}.md").write_text(text, encoding="utf-8")

    def test_new_to_done(self):
        r = self.ok("new", "--name", "e2e", "--root", "personal")
        proj = Path(r["path"])
        self.assertEqual((r["method"], r["lane"], r["phase"], r["stage"]), ("spec", "standard", "define", "idea"))
        self.assertEqual(r["docs"]["all"], ["han/brief.md", "han/spec.md", "han/plan.md", "han/tasks.md", "han/decisions.md", "han/method.json"])
        self.assertEqual(r["next"]["command"], "/han:idea")
        self.assertTrue((proj / "han" / "method.json").is_file())
        claude = (proj / "CLAUDE.md").read_text()
        for doc in r["docs"]["all"]:
            self.assertIn(f"`{doc}`", claude)
        self.assertNotIn("{{", claude + (proj / "README.md").read_text())

        # Untouched templates: not ready, with reasons from the module.
        code, o, _ = self.run_han("check", "--name", "e2e")
        self.assertEqual(code, 1)
        self.assertTrue(any("Decision" in e for e in json.loads(o)["errors"]))
        self.fill(proj)

        self.assertEqual(self.run_han("phase", "--name", "e2e", "--to", "define:brief-approved")[0], 1)
        self.assertEqual(self.entry("e2e")["stage"], "idea")
        r = self.ok("phase", "--name", "e2e", "--to", "define:brief-approved", "--approved")
        self.assertEqual((r["phase"], r["stage"], r["next"]["command"]), ("define", "brief-approved", "/han:spec"))
        self.assertIn("Status: approved", (proj / "han" / "brief.md").read_text())

        code, _, err = self.run_han("phase", "--name", "e2e", "--to", "building")
        self.assertEqual(code, 1)
        self.assertIn("not ready", err)
        r = self.ok("phase", "--name", "e2e", "--to", "define:spec-approved", "--approved")
        self.assertEqual((r["stage"], r["status_line"]), ("spec-approved", "spec approved, 1/3 tasks done"))
        rep = self.ok("define", "report", "--name", "e2e")
        self.assertTrue(rep["ready"])
        self.assertEqual([a["id"] for a in rep["requirements"][0]["acceptance"]], ["R1.1"])
        self.assertEqual([(t["id"], t["done"], t["parallel"], t["refs"]) for t in rep["tasks"]],
                         [("T1", True, False, ["R1"]), ("T2", False, True, ["R2"]), ("T3", False, True, ["R1", "R2"])])
        self.assertEqual(rep["docs"]["how"], "han/plan.md")

        r = self.ok("phase", "--name", "e2e", "--to", "building")
        self.assertEqual(r["phase"], "building")
        code, _, err = self.run_han("phase", "--name", "e2e", "--to", "done")
        self.assertEqual(code, 1)
        self.assertIn("2 open task(s): T2, T3", err)

        actions = self.tmp / "a.json"
        actions.write_text(json.dumps({"actions": [{"type": "task_done", "id": "T2"}, {"type": "task_done", "id": "T3"},
                                                    {"type": "decision", "text": "Use stdlib only\nContext: none needed."}]}))
        res = self.ok("define", "update", "--name", "e2e", "--file", str(actions))
        self.assertEqual((res["ok"], res["applied"]), (True, 3))
        self.assertEqual((proj / "han" / "tasks.md").read_text().count("- [x]"), 3)
        self.assertIn("## 2026-01-02 - Use stdlib only", (proj / "han" / "decisions.md").read_text())
        r = self.ok("phase", "--name", "e2e", "--to", "done")
        self.assertEqual((r["phase"], r["status_line"], r["next"]), ("done", "spec approved, 3/3 tasks done", None))

    def test_fast_lane_through_the_core(self):
        r = self.ok("new", "--name", "quickie", "--root", "work", "--lane", "fast", "--language", "tr")
        proj = Path(r["path"])
        self.assertEqual((r["lane"], r["docs"]["all"]), ("fast", ["han/brief.md", "han/tasks.md", "han/decisions.md", "han/method.json"]))
        self.assertFalse((proj / "han" / "spec.md").exists())
        self.assertIn("## Sorun", (proj / "han" / "brief.md").read_text())
        self.assertIn("Yöntem: spec (fast hattı)", (proj / "CLAUDE.md").read_text())
        for f in ("brief", "tasks"):
            text = (SPEC_FIX / "tr" / f"{f}.md").read_text(encoding="utf-8").replace("Status: approved", "Status: draft")
            (proj / "han" / f"{f}.md").write_text(text, encoding="utf-8")
        self.assertEqual(self.run_han("phase", "--name", "quickie", "--to", "define:spec-approved", "--approved")[0], 1)
        r = self.ok("phase", "--name", "quickie", "--to", "define:brief-approved", "--approved")
        self.assertEqual(r["stage"], "brief-approved")
        rep = self.ok("define", "report", "--name", "quickie")
        self.assertTrue(rep["ready"])
        self.assertEqual(rep["docs"]["how"], "han/brief.md")
        self.assertEqual(rep["stages"], ["idea", "brief-approved"])
        self.ok("phase", "--name", "quickie", "--to", "building")

    def test_core_templates_render_in_both_languages(self):
        for lang, marker in (("en", "Read the project documents first"), ("tr", "Önce proje belgelerini oku")):
            proj = Path(self.ok("new", "--name", f"p-{lang}", "--root", "personal", "--language", lang)["path"])
            claude = (proj / "CLAUDE.md").read_text()
            self.assertIn(marker, claude)
            self.assertIn("`han/spec.md`", claude)
            self.assertNotIn("{{", claude)

    def test_check_stage_alias_with_the_real_module(self):
        proj = Path(self.ok("new", "--name", "al", "--root", "personal")["path"])
        self.fill(proj)
        code, o, e = self.run_han("check", "--name", "al", "--stage", "brief")
        self.assertEqual((code, json.loads(o)["errors"]), (1, ["approval by the user is required (approved_by_user: true)"]))
        self.assertIn("deprecated", e)
        self.assertEqual(self.run_han("check", "--name", "al", "--stage", "spec")[0], 1)
        self.assertEqual(self.run_han("check", "--name", "al", "--stage", "build")[0], 1)

    def test_existing_0_2_project_keeps_working(self):
        """A project entry from before methods: phase and lane are mapped; the module falls back to the documents."""
        proj = self.tmp / "old"
        (proj / "han").mkdir(parents=True)
        for f in ("brief", "spec", "plan", "tasks"):
            shutil.copyfile(SPEC_FIX / "en" / f"{f}.md", proj / "han" / f"{f}.md")
        (proj / "han" / "decisions.md").write_text("# d\n")
        (self.home / "projects.json").write_text(json.dumps([
            {"name": "old", "path": str(proj), "root": "personal", "kind": "personal", "lane": "full", "phase": "spec-approved",
             "language": "en", "created": "x", "updated": "x"}]))
        rep = self.ok("define", "report", "--name", "old")
        self.assertEqual((rep["lane"], rep["stage"], rep["ready"]), ("standard", "spec-approved", True))
        r = self.ok("phase", "--name", "old", "--to", "building")
        self.assertEqual((r["method"], r["phase"], r["stage"]), ("spec", "building", "spec-approved"))


class EndToEndQuick(Base):
    """The real built-in quick module through the core: no core change is needed to use another method."""

    SCOPE = """# e2e — scope
Status: draft

## Goal
Print a greeting.

## Acceptance
- A1: running the tool prints hello
- A2: running it with a name prints hello and the name

## Tasks
- [ ] T1 [P] Write `src/greet.py` with tests (A1, A2)
- [ ] T2 Add a README (A1)

## Notes
"""

    def setUp(self):
        super().setUp()
        for name, val in (("BUILTIN_MODULES_DIR", REPO / "modules"), ("TEMPLATES_DIR", REPO / "templates"),
                          ("DEFAULTS_DIR", REPO / "defaults")):
            p = mock.patch.object(han, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.init_with_roots()

    def test_new_to_done(self):
        r = self.ok("new", "--name", "e2e", "--root", "personal", "--method", "quick")
        proj = Path(r["path"])
        self.assertEqual((r["method"], r["lane"], r["phase"], r["stage"]), ("quick", "standard", "define", "draft"))
        self.assertEqual(r["docs"]["all"], ["han/scope.md", "han/decisions.md"])
        self.assertTrue(r["guides"]["idea"])
        self.assertIsNone(r["guides"]["define"])
        self.assertIn("`han/scope.md`", (proj / "CLAUDE.md").read_text())
        self.assertEqual(self.ok("define", "guide", "--name", "e2e")["method"], "quick")
        self.assertEqual(self.run_han("define", "guide", "--name", "e2e", "--which", "define")[0], 1)

        self.assertEqual(self.run_han("check", "--name", "e2e")[0], 1)
        (proj / "han" / "scope.md").write_text(self.SCOPE, encoding="utf-8")
        code, o, _ = self.run_han("check", "--name", "e2e", "--to", "approved")
        self.assertEqual((code, json.loads(o)["errors"]), (1, ["approval by the user is required (approved_by_user: true)"]))
        self.assertEqual(self.run_han("phase", "--name", "e2e", "--to", "building")[0], 1)
        r = self.ok("phase", "--name", "e2e", "--to", "define:approved", "--approved")
        self.assertEqual((r["phase"], r["stage"], r["next"]["command"]), ("define", "approved", "/han:build"))
        self.assertIn("Status: approved", (proj / "han" / "scope.md").read_text())

        rep = self.ok("define", "report", "--name", "e2e")
        self.assertTrue(rep["ready"])
        self.assertEqual(rep["docs"]["how"], "han/scope.md")
        self.assertEqual([a["id"] for a in rep["requirements"][0]["acceptance"]], ["A1", "A2"])
        r = self.ok("phase", "--name", "e2e", "--to", "building")
        self.assertEqual(r["phase"], "building")
        code, _, err = self.run_han("phase", "--name", "e2e", "--to", "done")
        self.assertEqual(code, 1)
        self.assertIn("2 open task(s): T1, T2", err)

        actions = self.tmp / "a.json"
        actions.write_text(json.dumps({"actions": [{"type": "task_done", "id": "T1"}, {"type": "task_done", "id": "T2"},
                                                    {"type": "decision", "text": "Use stdlib only"}]}))
        res = self.ok("define", "update", "--name", "e2e", "--file", str(actions))
        self.assertEqual((res["ok"], res["applied"]), (True, 3))
        self.assertIn("## 2026-01-02 - Use stdlib only", (proj / "han" / "decisions.md").read_text())
        r = self.ok("phase", "--name", "e2e", "--to", "done")
        self.assertEqual((r["phase"], r["status_line"], r["next"]), ("done", "approved, 2/2 tasks done", None))

    def test_unknown_lane_is_refused_by_the_manifest(self):
        code, _, err = self.run_han("new", "--name", "x", "--root", "personal", "--method", "quick", "--lane", "fast")
        self.assertEqual(code, 1)
        self.assertIn("not offered", err)

    def test_disabling_spec_leaves_quick_working(self):
        self.ok("config", "set", "default_method", "quick")
        self.ok("module", "disable", "--name", "spec")
        code, _, err = self.run_han("new", "--name", "nope", "--root", "personal", "--method", "spec")
        self.assertEqual(code, 1)
        self.assertIn("module enable --name spec", err)
        r = self.ok("new", "--name", "q", "--root", "work")
        self.assertEqual(r["method"], "quick")
        methods = {m["name"]: m for m in self.ok("define", "methods")}
        self.assertTrue(methods["spec"]["disabled"])
        self.assertTrue(methods["quick"]["default"])
        (Path(r["path"]) / "han" / "scope.md").write_text(self.SCOPE, encoding="utf-8")
        self.ok("phase", "--name", "q", "--to", "define:approved", "--approved")
        self.assertEqual(self.ok("phase", "--name", "q", "--to", "building")["phase"], "building")
        self.assertEqual(self.ok("list")[0]["method"], "quick")

    def test_the_default_method_cannot_be_a_disabled_one(self):
        code, _, err = self.run_han("module", "disable", "--name", "spec")
        self.assertEqual(code, 1)
        self.assertIn("default method", err)
        self.ok("config", "set", "default_method", "quick")
        self.ok("module", "disable", "--name", "spec")
        self.assertEqual(self.run_han("config", "set", "default_method", "spec")[0], 1)


class SecondReviewFixes(Base):
    """Behaviour added after the 0.3 review: context documents, build guide, core decisions, refusals and pruning."""

    def setUp(self):
        super().setUp()
        self.use_fake_method()
        self.ok("new", "--name", "demo", "--root", "personal")
        self.proj = self.roots / "p" / "demo"

    def report_obj(self):
        return json.loads(json.dumps({
            "contract": "define-report/v1", "method": "m", "stage": "a", "stages": ["a"], "lane": "standard", "ready": False,
            "gate": {"ok": True, "errors": [], "warnings": [], "open_items": 0}, "requirements": [], "tasks": [],
            "docs": {"how": None, "decisions": None, "all": ["han/x.md"]}, "next": None, "status_line": "s"}))

    def test_docs_context_is_optional_and_validated(self):
        o = self.report_obj()
        self.assertEqual(han.validate_contract("define-report/v1", o), [])
        o["docs"]["context"] = ["han/x.md"]
        self.assertEqual(han.validate_contract("define-report/v1", o), [])
        for bad in ("han/x.md", ["/abs"], ["../x"], [1]):
            o["docs"]["context"] = bad
            errors = han.validate_contract("define-report/v1", o)
            self.assertTrue(any("docs.context" in e for e in errors), (bad, errors))

    def test_docs_context_defaults_to_all(self):
        rep = self.ok("define", "report", "--name", "demo")
        self.assertEqual(rep["docs"]["context"], rep["docs"]["all"])

    def test_build_guide_is_a_manifest_key(self):
        d = write_fake_define(self.tmp / "mods", "withbuild",
                              guides={"idea": "${MODULE_ROOT}/guides/idea.md", "build": "${MODULE_ROOT}/guides/build.md"})
        self.assertEqual(han.validate_manifest(json.loads((d / "han-module.json").read_text())), [])
        self.assertTrue(any("build.md" in e or "not found" in e for e in han.guide_problems(
            json.loads((d / "han-module.json").read_text()), d)))
        (d / "guides" / "build.md").write_text("Build guide of withbuild\n")
        self.ok("module", "add", "--path", str(d))
        self.ok("new", "--name", "wb", "--root", "personal", "--method", "withbuild")
        r = self.ok("define", "guide", "--name", "wb", "--which", "build")
        self.assertEqual(r["content"], "Build guide of withbuild\n")
        code, o, _ = self.run_han("define", "guide", "--name", "demo", "--which", "build")
        self.assertEqual((code, json.loads(o)["content"]), (1, None))

    def test_building_with_nothing_cached_continues_building(self):
        self.make_project("old", phase="building", stage="approved")
        self.assertEqual(self.entry("old")["next"], {"text": "Continue building", "command": "/han:build"})
        self.make_project("old2", phase="define")
        self.assertIsNone(self.entry("old2")["next"])

    def test_missing_project_folder_is_refused_and_not_recreated(self):
        shutil.rmtree(self.proj)
        for argv in (("define", "report", "--name", "demo"), ("check", "--name", "demo"),
                     ("define", "gate", "--name", "demo", "--to", "review"),
                     ("phase", "--name", "demo", "--to", "define:review")):
            code, _, err = self.run_han(*argv)
            self.assertEqual(code, 2, argv)
            self.assertIn("does not exist", err)
        (self.tmp / "a.json").write_text(json.dumps({"actions": [{"type": "task_done", "id": "T1"}]}))
        self.assertEqual(self.run_han("define", "update", "--name", "demo", "--file", str(self.tmp / "a.json"))[0], 2)
        self.assertFalse(self.proj.exists())
        self.ok("phase", "--name", "demo", "--to", "dropped")

    def test_plugin_stages_core_and_method_declared(self):
        d = write_fake_define(self.tmp / "mods", "declares", plugin_stages=["review-time"])
        self.ok("module", "add", "--path", str(d))

        def add(stages):
            f = self.tmp / "pl.json"
            f.write_text(json.dumps({"name": "e", "command": "/e:r", "summary": "s", "stages": stages, "kinds": ["work"]}))
            return self.run_han("plugin", "add", "--file", str(f))
        self.assertEqual(add(["define", "build", "release", "review-time"])[0], 0)
        code, _, err = add(["idea"])
        self.assertEqual(code, 1)
        self.assertIn("stages", err)
        bad = write_fake_define(self.tmp / "mods", "badstages", plugin_stages=["Bad Name"])
        self.assertEqual(self.run_han("module", "add", "--path", str(bad))[0], 1)

    def test_core_keeps_decisions_when_the_method_has_none(self):
        text = (self.proj / "han" / "decisions.md").read_text()
        self.assertTrue(text.startswith("# demo — decisions"))
        f = self.tmp / "a.json"
        f.write_text(json.dumps({"actions": [{"type": "decision", "text": "Use X\nbecause Y"}]}))
        res = self.ok("define", "update", "--name", "demo", "--file", str(f))
        self.assertEqual((res["ok"], res["applied"]), (True, 1))
        self.assertTrue((self.proj / "han" / "decisions.md").read_text().endswith("## 2026-01-02 - Use X\nbecause Y\n"))
        index = [json.loads(l)["action"] for l in (self.proj / "han" / "runs" / "index.jsonl").read_text().splitlines()]
        self.assertEqual(index, ["scaffold"])
        f.write_text(json.dumps({"actions": [{"type": "decision", "text": ""}]}))
        self.assertEqual(self.run_han("define", "update", "--name", "demo", "--file", str(f))[0], 1)

    def test_report_run_folders_are_pruned_to_the_newest_twenty(self):
        runs = self.proj / "han" / "runs"
        for i in range(25):
            (runs / f"2025010{i // 10}-0000{i % 10:02d}" / "define-report").mkdir(parents=True)
        self.ok("define", "report", "--name", "demo")
        left = sorted(d.parent.name for d in runs.glob("*/define-report"))
        self.assertEqual(len(left), 20)
        self.assertNotIn("20250100-000000", left)
        self.assertTrue((runs / "index.jsonl").is_file())


class Shipped(unittest.TestCase):
    def test_default_roots_are_the_documented_placeholders(self):
        cfg = json.loads((REPO / "defaults" / "config.json").read_text())
        self.assertEqual([r["path"] for r in cfg["roots"]], ["~/projects/personal", "~/projects/work"])
        self.assertEqual([(r["id"], r["kind"]) for r in cfg["roots"]], [("personal", "personal"), ("work", "work")])
        self.assertEqual(cfg["default_method"], "spec")

    def test_skills_and_agents_are_method_free(self):
        files = list((REPO / "skills").glob("*/SKILL.md")) + list((REPO / "agents").glob("*.md"))
        self.assertTrue(files)
        for f in files:
            text = f.read_text(encoding="utf-8")
            for word in ("brief.md", "spec.md", "plan.md", "tasks.md", "decisions.md", "scope.md", "[QUESTION]", "WHEN ", "### R"):
                self.assertNotIn(word, text, f"{f.name}: {word}")

    def test_shipped_core_templates_are_method_free(self):
        for lang in ("en", "tr"):
            names = sorted(p.name for p in (REPO / "templates" / lang).iterdir())
            self.assertEqual(names, ["CLAUDE.md", "README.md", "claude-block.md"])
            for f in names:
                text = (REPO / "templates" / lang / f).read_text(encoding="utf-8")
                for word in ("brief", "spec.md", "plan.md", "tasks.md", "WHEN"):
                    self.assertNotIn(word, text, f"{lang}/{f}: {word}")


class AdoptBase(Base):
    README = b"# Old project\n\nSome text without a trailing newline"
    CLAUDE = b"# Rules\r\nKeep this \xc3\xa7 exactly.\n"
    IGNORE = b"build/\n*.log\n"

    def setUp(self):
        super().setUp()
        self.use_fake_method()
        self.old = self.roots / "p" / "old"

    def make_repo(self, path=None, claude=True, ignore=True, readme=True, git=True):
        path = path or self.old
        path.mkdir(parents=True)
        if git:
            subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
        if readme:
            (path / "README.md").write_bytes(self.README)
        if claude:
            (path / "CLAUDE.md").write_bytes(self.CLAUDE)
        if ignore:
            (path / ".gitignore").write_bytes(self.IGNORE)
        return path

    def adopt(self, path, *extra, name="old"):
        extra = extra if "--docs" in extra else ("--docs", "inside", *extra)
        return self.ok("adopt", "--path", str(path), "--name", name, *extra)

    def adopt_fails(self, path, *extra, name="old", code=1):
        extra = extra if "--docs" in extra else ("--docs", "inside", *extra)
        c, _, err = self.run_han("adopt", "--path", str(path), "--name", name, *extra)
        self.assertEqual(c, code, err)
        return err


class Adopt(AdoptBase):
    def test_happy_path_touches_only_the_marked_blocks(self):
        proj = self.make_repo()
        r = self.adopt(proj)
        self.assertEqual((r["adopted"], r["cycle"], r["cycles"], r["root"], r["kind"], r["phase"], r["stage"]),
                         (True, 1, [], "personal", "personal", "define", "draft"))
        self.assertEqual(r["path"], str(proj))
        self.assertEqual((proj / "README.md").read_bytes(), self.README)
        claude = (proj / "CLAUDE.md").read_bytes()
        self.assertTrue(claude.startswith(self.CLAUDE + b"\n<!-- han:start -->\n"))
        self.assertTrue(claude.endswith(b"<!-- han:end -->\n"))
        self.assertIn(b"Han block: fake, lane standard\nDocs: `han/fake.md`, `han/decisions.md`\nDecisions: han/decisions.md", claude)
        ignore = (proj / ".gitignore").read_bytes()
        self.assertEqual(ignore, self.IGNORE + b"\n# han:start\nhan/runs/\n# han:end\n")
        self.assertTrue((proj / "han" / "fake.md").is_file())
        self.assertTrue((proj / "han" / "decisions.md").is_file())
        self.assertEqual(r["touched"], {"CLAUDE.md": "appended", ".gitignore": "appended", "git_init": False})
        self.assertEqual(r["warnings"], [])
        self.assertEqual(r["docs_dir"], str(proj / "han"))
        entry = self.entry("old")
        self.assertEqual((entry["adopted"], entry["cycle"], entry["claude_md_created"]), (True, 1, False))
        runs = list((proj / "han" / "runs").glob("*/define-scaffold/input.json"))
        self.assertEqual(len(runs), 1)
        self.assertIs(json.loads(runs[0].read_text())["existing"], True)
        status = subprocess.run(["git", "-C", str(proj), "check-ignore", "han/runs/x"], capture_output=True, text=True)
        self.assertEqual(status.returncode, 0)

    def test_where_inside_an_adopted_project(self):
        proj = self.make_repo()
        (proj / "src").mkdir()
        self.adopt(proj)
        r = self.ok("where", "--cwd", str(proj / "src"))
        self.assertEqual((r["name"], r["adopted"], r["cycle"], r["phase"]), ("old", True, 1, "define"))

    def test_missing_claude_md_and_gitignore_are_created(self):
        proj = self.make_repo(claude=False, ignore=False)
        r = self.adopt(proj)
        text = (proj / "CLAUDE.md").read_text()
        self.assertTrue(text.startswith("<!-- han:start -->\n") and text.endswith("<!-- han:end -->\n"))
        self.assertEqual((proj / ".gitignore").read_text(), "# han:start\nhan/runs/\n# han:end\n")
        self.assertEqual(r["touched"]["CLAUDE.md"], "created")
        self.assertTrue(self.entry("old")["claude_md_created"])
        self.assertEqual((proj / "README.md").read_bytes(), self.README)

    def test_existing_block_is_replaced_not_duplicated(self):
        text = "intro\n\n<!-- han:start -->\nold words\n<!-- han:end -->\n\ntail\n"
        new, how, _ = han.put_block(text, han.CLAUDE_BLOCK_MARKERS, "fresh")
        self.assertEqual((how, new), ("replaced", "intro\n\n<!-- han:start -->\nfresh\n<!-- han:end -->\n\ntail\n"))
        self.assertEqual(han.remove_block(new, han.CLAUDE_BLOCK_MARKERS), "intro\n\ntail\n")
        self.assertIsNone(han.remove_block("no block", han.CLAUDE_BLOCK_MARKERS))

    def test_kind_from_the_containing_root_else_kind_option(self):
        work = self.make_repo(self.roots / "w" / "job")
        self.assertEqual(self.adopt(work, name="job")["kind"], "work")
        outside = self.make_repo(self.tmp / "elsewhere" / "tool")
        err = self.adopt_fails(outside, name="tool")
        self.assertIn("--kind", err)
        self.assertEqual(self.adopt(outside, "--kind", "personal", name="tool")["root"], None)
        mixed = self.make_repo(self.roots / "p" / "mixed")
        err = self.adopt_fails(mixed, "--kind", "work", name="mixed")
        self.assertIn("disagrees", err)
        explicit = self.make_repo(self.tmp / "x" / "e")
        self.assertEqual(self.adopt(explicit, "--root", "work", name="e")["kind"], "work")

    def test_method_policy_is_checked(self):
        self.use_fake_method("narrow", kinds=["personal"])
        work = self.make_repo(self.roots / "w" / "job")
        err = self.adopt_fails(work, "--method", "narrow", name="job")
        self.assertIn("not allowed for work", err)
        self.assertFalse((work / "han").exists())
        self.use_fake_method("rooted", roots=["work"])
        err = self.adopt_fails(self.make_repo(), "--method", "rooted")
        self.assertIn("not allowed in root", err)

    def test_refusals(self):
        self.assertIn("not exist", self.adopt_fails(self.tmp / "nope"))
        f = self.tmp / "file.txt"
        f.write_text("x")
        self.assertIn("not a directory", self.adopt_fails(f))
        self.assertIn("filesystem root", self.adopt_fails("/", "--kind", "personal"))
        fake_home = self.tmp / "fakehome"
        fake_home.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            self.assertIn("home folder", self.adopt_fails(fake_home, "--kind", "personal"))
            self.assertIn("home folder", self.adopt_fails("~", "--kind", "personal"))
        (self.roots / "p").mkdir(exist_ok=True)
        self.assertIn("root 'personal' itself", self.adopt_fails(self.roots / "p"))
        proj = self.make_project("demo")
        (proj / "sub").mkdir()
        self.assertIn("registered project 'demo'", self.adopt_fails(proj / "sub", "--kind", "personal"))
        self.assertIn("registered project 'demo'", self.adopt_fails(proj, "--kind", "personal"))
        self.assertIn("contains the registered project", self.adopt_fails(proj.parent, "--kind", "personal"))
        managed = self.make_repo()
        (managed / "han").mkdir()
        self.assertIn("already exists", self.adopt_fails(managed))
        ok = self.make_repo(self.roots / "p" / "fine")
        self.adopt(ok, name="fine")
        self.assertIn("already exists", self.adopt_fails(self.make_repo(self.roots / "p" / "other"), name="fine"))

    def test_not_a_git_work_tree_is_refused_with_a_hint(self):
        proj = self.make_repo(git=False)
        err = self.adopt_fails(proj, code=2)
        self.assertIn("git init", err)
        self.assertIn("--git-init", err)
        self.assertFalse((proj / "han").exists())
        self.assertFalse((proj / ".git").exists())
        self.assertEqual((proj / "CLAUDE.md").read_bytes(), self.CLAUDE)

    def test_git_init_changes_nothing_else(self):
        proj = self.make_repo(git=False)
        r = self.adopt(proj, "--git-init")
        self.assertTrue((proj / ".git").is_dir())
        self.assertTrue(r["touched"]["git_init"])
        self.assertEqual((proj / "README.md").read_bytes(), self.README)
        head = subprocess.run(["git", "-C", str(proj), "symbolic-ref", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(head, "refs/heads/main")

    def test_email_policy_mismatch_warns_and_never_sets_the_email(self):
        proj = self.make_repo()
        subprocess.run(["git", "-C", str(proj), "config", "--local", "user.email", "repo@example.com"], check=True)
        self.ok("config", "set", "policies.personal.git_email", "me@example.com")
        r = self.adopt(proj)
        self.assertEqual(len(r["warnings"]), 1)
        self.assertIn("me@example.com", r["warnings"][0])
        self.assertIn("repo@example.com", r["warnings"][0])
        email = subprocess.run(["git", "-C", str(proj), "config", "--local", "user.email"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(email, "repo@example.com")

    def test_email_policy_match_is_silent(self):
        proj = self.make_repo()
        subprocess.run(["git", "-C", str(proj), "config", "--local", "user.email", "me@example.com"], check=True)
        self.ok("config", "set", "policies.personal.git_email", "me@example.com")
        self.assertEqual(self.adopt(proj)["warnings"], [])

    def test_scaffold_failure_rolls_back_everything(self):
        proj = self.make_repo()
        with mock.patch.dict(os.environ, {"FAKE_MODE": "scaffold-fail"}):
            self.adopt_fails(proj)
        self.assertFalse((proj / "han").exists())
        self.assertEqual((proj / "CLAUDE.md").read_bytes(), self.CLAUDE)
        self.assertEqual((proj / ".gitignore").read_bytes(), self.IGNORE)
        self.assertEqual(self.ok("list"), [])

    def test_late_failure_restores_files_byte_for_byte(self):
        for git in (True, False):
            with self.subTest(git=git):
                path = self.roots / "p" / f"late{git}"
                proj = self.make_repo(path, git=git)
                with mock.patch.object(han, "detect_platforms", side_effect=han.Fail("boom")):
                    self.adopt_fails(proj, *([] if git else ["--git-init"]), name=f"late{git}")
                self.assertFalse((proj / "han").exists())
                self.assertEqual((proj / "CLAUDE.md").read_bytes(), self.CLAUDE)
                self.assertEqual((proj / ".gitignore").read_bytes(), self.IGNORE)
                self.assertEqual((proj / "README.md").read_bytes(), self.README)
                self.assertEqual((proj / ".git").exists(), git)
                self.assertEqual(self.ok("list"), [])

    def test_late_failure_removes_files_han_would_have_created(self):
        proj = self.make_repo(claude=False, ignore=False)
        with mock.patch.object(han, "detect_platforms", side_effect=han.Fail("boom")):
            self.adopt_fails(proj)
        self.assertFalse((proj / "CLAUDE.md").exists())
        self.assertFalse((proj / ".gitignore").exists())
        self.assertFalse((proj / "han").exists())


class Detach(AdoptBase):
    def test_detach_removes_blocks_and_keeps_han(self):
        proj = self.make_repo()
        self.adopt(proj)
        r = self.ok("detach", "--name", "old")
        self.assertEqual((r["detached"], r["han_kept"], r["adopted"]), ("old", True, True))
        self.assertIn("han/", r["message"])
        self.assertEqual((proj / "CLAUDE.md").read_bytes(), self.CLAUDE)
        self.assertEqual((proj / ".gitignore").read_bytes(), self.IGNORE)
        self.assertEqual((proj / "README.md").read_bytes(), self.README)
        self.assertTrue((proj / "han" / "fake.md").is_file())
        self.assertEqual(self.ok("list"), [])
        self.assertEqual(self.run_han("detach", "--name", "old")[0], 1)

    def test_detach_deletes_files_han_created_when_only_the_block_was_in_them(self):
        proj = self.make_repo(claude=False, ignore=False)
        self.adopt(proj)
        r = self.ok("detach", "--name", "old")
        self.assertEqual(r["removed"], {"CLAUDE.md": "deleted", ".gitignore": "deleted"})
        self.assertFalse((proj / "CLAUDE.md").exists())
        self.assertTrue((proj / "han").is_dir())

    def test_detach_keeps_a_created_file_that_gained_other_content(self):
        proj = self.make_repo(claude=False)
        self.adopt(proj)
        with open(proj / "CLAUDE.md", "a") as f:
            f.write("\nmine\n")
        self.ok("detach", "--name", "old")
        self.assertEqual((proj / "CLAUDE.md").read_text(), "\nmine\n")

    def test_detach_of_a_new_project_only_unregisters(self):
        r = self.ok("new", "--name", "mine", "--root", "personal")
        proj = Path(r["path"])
        before = (proj / "CLAUDE.md").read_bytes()
        out = self.ok("detach", "--name", "mine")
        self.assertEqual((out["adopted"], out["removed"], out["han_kept"]), (False, {}, True))
        self.assertEqual((proj / "CLAUDE.md").read_bytes(), before)
        self.assertTrue(proj.is_dir())
        self.assertEqual(self.ok("list"), [])


class Cycles(AdoptBase):
    def finish(self, name, phase="done"):
        projects = json.loads((self.home / "projects.json").read_text())
        for p in projects:
            if p["name"] == name:
                p["phase"] = phase
        (self.home / "projects.json").write_text(json.dumps(projects))

    def test_cycle_archives_documents_and_starts_again(self):
        r = self.ok("new", "--name", "mine", "--root", "personal")
        proj = Path(r["path"])
        actions = self.tmp / "a.json"
        actions.write_text(json.dumps({"actions": [{"type": "decision", "text": "Keep it small"}]}))
        self.ok("define", "update", "--name", "mine", "--file", str(actions))
        (proj / "han" / "fake.md").write_text("cycle one\n")
        decisions = (proj / "han" / "decisions.md").read_text()
        self.assertIn("Keep it small", decisions)
        self.finish("mine")
        out = self.ok("cycle", "--name", "mine", "--title", "first-round")
        self.assertEqual((out["phase"], out["stage"], out["cycle"]), ("define", "draft", 2))
        self.assertEqual(out["archived_to"], "han/archive/2026-01-02-first-round")
        self.assertEqual((proj / "han/archive/2026-01-02-first-round/fake.md").read_text(), "cycle one\n")
        self.assertEqual((proj / "han" / "fake.md").read_text(), "# mine\n")
        self.assertEqual((proj / "han" / "decisions.md").read_text(), decisions)
        self.assertFalse((proj / "han/archive/2026-01-02-first-round/decisions.md").exists())
        entry = self.entry("mine")
        self.assertEqual(entry["cycles"], [{"cycle": 1, "title": "first-round",
                                            "archived_to": "han/archive/2026-01-02-first-round",
                                            "started": "2026-01-02", "finished": entry["cycles"][0]["finished"]}])
        self.assertEqual(entry["cycle"], 2)
        runs = sorted((proj / "han" / "runs").glob("*/define-scaffold/input.json"))
        last = json.loads(runs[-1].read_text())
        self.assertIs(last["existing"], True)
        self.assertEqual(last["archives"], ["han/archive/2026-01-02-first-round"])
        self.assertNotIn("existing", json.loads(runs[0].read_text()))

    def test_second_cycle_lists_every_archive(self):
        proj = Path(self.ok("new", "--name", "mine", "--root", "personal")["path"])
        self.finish("mine")
        self.ok("cycle", "--name", "mine", "--title", "one")
        self.finish("mine", "dropped")
        with mock.patch.dict(os.environ, {"HAN_TODAY": "2026-02-03"}):
            out = self.ok("cycle", "--name", "mine", "--title", "two")
        self.assertEqual(out["archives"], ["han/archive/2026-01-02-one", "han/archive/2026-02-03-two"])
        self.assertEqual(out["cycle"], 3)
        self.assertEqual([c["title"] for c in self.entry("mine")["cycles"]], ["one", "two"])
        last = json.loads(sorted((proj / "han" / "runs").glob("*/define-scaffold/input.json"))[-1].read_text())
        self.assertEqual(last["archives"], out["archives"])

    def test_cycle_works_in_an_adopted_project(self):
        proj = self.make_repo()
        self.adopt(proj)
        self.finish("old")
        out = self.ok("cycle", "--name", "old", "--title", "next")
        self.assertEqual((out["adopted"], out["cycle"]), (True, 2))
        self.assertTrue((proj / "han/archive/2026-01-02-next/fake.md").is_file())
        self.assertEqual((proj / "README.md").read_bytes(), self.README)

    def test_refused_while_not_finished(self):
        self.ok("new", "--name", "mine", "--root", "personal")
        for phase in ("define", "building", "parked"):
            self.finish("mine", phase)
            code, _, err = self.run_han("cycle", "--name", "mine", "--title", "x")
            self.assertEqual(code, 1, phase)
            self.assertIn(phase, err)
        self.assertFalse((Path(self.entry("mine")["path"]) / "han" / "archive").exists())

    def test_bad_slugs_and_existing_archive_are_refused(self):
        proj = Path(self.ok("new", "--name", "mine", "--root", "personal")["path"])
        self.finish("mine")
        for bad in ("Bad", "x_y", "a b", "a/b", "..", "x" * 42, ""):
            self.assertEqual(self.run_han("cycle", "--name", "mine", "--title", bad)[0], 1, bad)
        (proj / "han/archive/2026-01-02-taken").mkdir(parents=True)
        code, _, err = self.run_han("cycle", "--name", "mine", "--title", "taken")
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        self.assertTrue((proj / "han" / "fake.md").is_file())

    def test_a_path_escaping_han_is_refused(self):
        proj = Path(self.ok("new", "--name", "mine", "--root", "personal")["path"])
        self.finish("mine")
        outside = self.tmp / "outside.md"
        outside.write_text("secret")
        (proj / "han" / "fake.md").unlink()
        (proj / "han" / "fake.md").symlink_to(outside)
        code, _, err = self.run_han("cycle", "--name", "mine", "--title", "x")
        self.assertEqual(code, 1)
        self.assertEqual(outside.read_text(), "secret")
        self.assertTrue((proj / "han" / "fake.md").is_symlink())

    def test_scaffold_failure_rolls_the_moves_back(self):
        proj = Path(self.ok("new", "--name", "mine", "--root", "personal")["path"])
        (proj / "han" / "fake.md").write_text("precious\n")
        self.finish("mine")
        with mock.patch.dict(os.environ, {"FAKE_MODE": "scaffold-fail"}):
            code, _, err = self.run_han("cycle", "--name", "mine", "--title", "x")
        self.assertEqual(code, 1)
        self.assertEqual((proj / "han" / "fake.md").read_text(), "precious\n")
        self.assertFalse((proj / "han" / "archive").exists())
        entry = self.entry("mine")
        self.assertEqual((entry["phase"], entry["cycle"], entry["cycles"]), ("done", 1, []))


class CyclesWithBuiltIns(Base):
    def setUp(self):
        super().setUp()
        for name, val in (("BUILTIN_MODULES_DIR", REPO / "modules"), ("TEMPLATES_DIR", REPO / "templates"),
                          ("DEFAULTS_DIR", REPO / "defaults")):
            p = mock.patch.object(han, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.init_with_roots()

    def finish(self, name):
        projects = json.loads((self.home / "projects.json").read_text())
        for p in projects:
            if p["name"] == name:
                p["phase"] = "done"
        (self.home / "projects.json").write_text(json.dumps(projects))

    def decide(self, name, text):
        actions = self.tmp / "a.json"
        actions.write_text(json.dumps({"actions": [{"type": "decision", "text": text}]}))
        self.ok("define", "update", "--name", name, "--file", str(actions))

    def test_spec_cycle(self):
        r = self.ok("new", "--name", "s", "--root", "personal")
        proj = Path(r["path"])
        fixture = SPEC_FIX / "en"
        for f in ("brief", "spec", "plan", "tasks"):
            (proj / "han" / f"{f}.md").write_text((fixture / f"{f}.md").read_text(encoding="utf-8"), encoding="utf-8")
        self.decide("s", "Use stdlib only")
        decisions = (proj / "han" / "decisions.md").read_text()
        old_brief = (proj / "han" / "brief.md").read_text()
        self.finish("s")
        out = self.ok("cycle", "--name", "s", "--title", "v1")
        arc = proj / "han/archive/2026-01-02-v1"
        self.assertEqual(sorted(p.name for p in arc.iterdir()), ["brief.md", "method.json", "plan.md", "spec.md", "tasks.md"])
        self.assertEqual((arc / "brief.md").read_text(), old_brief)
        self.assertEqual((proj / "han" / "decisions.md").read_text(), decisions)
        self.assertEqual((out["phase"], out["stage"], out["cycle"], out["lane"]), ("define", "idea", 2, "standard"))
        brief = (proj / "han" / "brief.md").read_text()
        self.assertIn("## Current state", brief)
        self.assertIn("- `han/archive/2026-01-02-v1`", brief)
        self.assertNotIn("han:existing", brief)
        self.assertEqual(self.ok("define", "report", "--name", "s")["stage"], "idea")
        self.assertEqual(self.entry("s")["cycle"], 2)

    def test_spec_new_has_no_current_state_but_adopt_has(self):
        new = Path(self.ok("new", "--name", "n", "--root", "personal")["path"])
        self.assertNotIn("Current state", (new / "han" / "brief.md").read_text())
        self.assertNotIn("han:existing", (new / "han" / "brief.md").read_text())
        old = self.roots / "p" / "old"
        old.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(old)], check=True)
        (old / "README.md").write_text("hi\n")
        r = self.ok("adopt", "--path", str(old), "--name", "old", "--language", "tr", "--docs", "inside")
        self.assertIn("## Mevcut durum", (old / "han" / "brief.md").read_text())
        self.assertIn("`han/brief.md`", (old / "CLAUDE.md").read_text())
        self.assertIn("Han", (old / "CLAUDE.md").read_text())
        self.assertEqual((old / "README.md").read_text(), "hi\n")
        self.assertEqual(r["docs"]["all"][-1], "han/method.json")

    def test_quick_cycle(self):
        r = self.ok("new", "--name", "q", "--root", "personal", "--method", "quick")
        proj = Path(r["path"])
        self.assertNotIn("Current state", (proj / "han" / "scope.md").read_text())
        (proj / "han" / "scope.md").write_text(EndToEndQuick.SCOPE, encoding="utf-8")
        self.decide("q", "Use stdlib only")
        old = (proj / "han" / "scope.md").read_text()
        self.finish("q")
        out = self.ok("cycle", "--name", "q", "--title", "round-one")
        self.assertEqual((proj / "han/archive/2026-01-02-round-one/scope.md").read_text(), old)
        scope = (proj / "han" / "scope.md").read_text()
        self.assertIn("## Current state", scope)
        self.assertIn("- `han/archive/2026-01-02-round-one`", scope)
        self.assertEqual((out["phase"], out["stage"], out["cycle"]), ("define", "draft", 2))
        rep = self.ok("define", "report", "--name", "q")
        self.assertEqual(rep["stage"], "draft")
        self.assertTrue(any("empty" in e or "acceptance" in e for e in rep["gate"]["errors"]))
        # The Current state section does not disturb the method's own headings.
        self.assertFalse(any("headings" in e for e in rep["gate"]["errors"]))

    def test_quick_adopt_and_detach(self):
        old = self.roots / "w" / "legacy"
        old.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(old)], check=True)
        r = self.ok("adopt", "--path", str(old), "--name", "legacy", "--method", "quick", "--docs", "inside")
        self.assertEqual((r["kind"], r["method"]), ("work", "quick"))
        self.assertIn("## Current state", (old / "han" / "scope.md").read_text())
        self.ok("detach", "--name", "legacy")
        self.assertFalse((old / "CLAUDE.md").exists())
        self.assertTrue((old / "han" / "scope.md").is_file())


class OutsideDocs(Base):
    """Adopted projects keep their documents in a workspace outside the project (the default)."""

    def setUp(self):
        super().setUp()
        for name, val in (("BUILTIN_MODULES_DIR", REPO / "modules"), ("TEMPLATES_DIR", REPO / "templates"),
                          ("DEFAULTS_DIR", REPO / "defaults")):
            p = mock.patch.object(han, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.init_with_roots()
        self.ws_dir = self.home / "workspaces"

    def repo(self, name="old", root="p", git=True):
        proj = self.roots / root / name
        (proj / "src").mkdir(parents=True)
        (proj / "README.md").write_text("# Old\n")
        (proj / "src" / "a.py").write_text("print(1)\n")
        if git:
            subprocess.run(["git", "init", "-q", "-b", "main", str(proj)], check=True)
        return proj

    def tree(self, proj):
        res = {}
        for dirpath, dirs, files in os.walk(proj):
            for f in files:
                path = Path(dirpath) / f
                res[str(path.relative_to(proj))] = hashlib.sha256(path.read_bytes()).hexdigest()
            for d in dirs:
                res[str((Path(dirpath) / d).relative_to(proj)) + "/"] = ""
        return res

    def decide(self, name, text="Use stdlib only"):
        actions = self.tmp / "a.json"
        actions.write_text(json.dumps({"actions": [{"type": "decision", "text": text}]}))
        return self.ok("define", "update", "--name", name, "--file", str(actions))

    def set_phase(self, name, phase):
        projects = json.loads((self.home / "projects.json").read_text())
        for p in projects:
            if p["name"] == name:
                p["phase"] = phase
        (self.home / "projects.json").write_text(json.dumps(projects))

    def test_outside_is_the_default_and_the_project_stays_byte_identical(self):
        proj = self.repo()
        before = self.tree(proj)
        r = self.ok("adopt", "--path", str(proj), "--name", "old")
        self.assertEqual(self.tree(proj), before, "the project tree changed, .git included")
        ws = self.ws_dir / "old"
        self.assertEqual((r["docs_mode"], r["docs_base"], r["docs_dir"]), ("outside", str(ws), str(ws / "han")))
        entry = self.entry("old")
        self.assertEqual((entry["docs"], entry["docs_base"], entry["adopted"], entry["cycle"]), ("outside", str(ws), True, 1))
        self.assertTrue((ws / "han" / "brief.md").is_file())
        self.assertIn("## Current state", (ws / "han" / "brief.md").read_text())
        self.assertTrue((ws / ".git").is_dir())
        self.assertEqual((ws / ".gitignore").read_text(), "han/runs/\n")
        self.assertFalse((proj / "han").exists())
        self.assertFalse((proj / "CLAUDE.md").exists())
        runs = list((ws / "han" / "runs").glob("*/define-scaffold/input.json"))
        inp = json.loads(runs[0].read_text())
        self.assertEqual((inp["project"], inp["docs_base"], inp["existing"]), (str(proj), str(ws), True))

    def test_spec_end_to_end_outside(self):
        proj = self.repo()
        before = self.tree(proj)
        self.ok("adopt", "--path", str(proj), "--name", "old")
        ws = self.ws_dir / "old"
        for f in ("brief", "spec", "plan", "tasks"):
            text = (SPEC_FIX / "en" / f"{f}.md").read_text(encoding="utf-8").replace("Status: approved", "Status: draft")
            (ws / "han" / f"{f}.md").write_text(text, encoding="utf-8")
        self.assertEqual(self.ok("define", "report", "--name", "old")["stage"], "idea")
        r = self.ok("phase", "--name", "old", "--to", "define:brief-approved", "--approved")
        self.assertEqual(r["stage"], "brief-approved")
        self.assertIn("Status: approved", (ws / "han" / "brief.md").read_text())
        self.ok("phase", "--name", "old", "--to", "define:spec-approved", "--approved")
        self.ok("phase", "--name", "old", "--to", "building")
        actions = self.tmp / "a.json"
        rep = self.ok("define", "report", "--name", "old")
        ids = [t["id"] for t in rep["tasks"]]
        actions.write_text(json.dumps({"actions": [{"type": "task_done", "id": i} for i in ids] +
                                                   [{"type": "decision", "text": "Use stdlib only"}]}))
        self.assertTrue(self.ok("define", "update", "--name", "old", "--file", str(actions))["ok"])
        self.assertIn("## ", (ws / "han" / "decisions.md").read_text())
        self.assertIn("Use stdlib only", (ws / "han" / "decisions.md").read_text())
        self.assertEqual(self.ok("phase", "--name", "old", "--to", "done")["phase"], "done")
        self.assertEqual(self.tree(proj), before)

        out = self.ok("cycle", "--name", "old", "--title", "first")
        self.assertEqual((out["cycle"], out["stage"], out["archived_to"]), (2, "idea", "han/archive/2026-01-02-first"))
        self.assertTrue((ws / "han/archive/2026-01-02-first/brief.md").is_file())
        self.assertIn("Use stdlib only", (ws / "han" / "decisions.md").read_text())
        self.assertIn("- `han/archive/2026-01-02-first`", (ws / "han" / "brief.md").read_text())
        self.assertFalse((proj / "han").exists())
        self.assertEqual(self.tree(proj), before)
        w = self.ok("where", "--cwd", str(proj / "src"))
        self.assertEqual((w["name"], w["docs_base"], w["docs_dir"], w["cycle"]), ("old", str(ws), str(ws / "han"), 2))
        self.assertIsNone(self.ok("where", "--cwd", str(ws)))

    def test_quick_end_to_end_outside(self):
        proj = self.repo()
        before = self.tree(proj)
        self.ok("adopt", "--path", str(proj), "--name", "old", "--method", "quick")
        ws = self.ws_dir / "old"
        (ws / "han" / "scope.md").write_text(EndToEndQuick.SCOPE, encoding="utf-8")
        self.assertEqual(self.ok("phase", "--name", "old", "--to", "define:approved", "--approved")["stage"], "approved")
        self.ok("phase", "--name", "old", "--to", "building")
        self.decide("old")
        actions = self.tmp / "b.json"
        actions.write_text(json.dumps({"actions": [{"type": "task_done", "id": "T1"}, {"type": "task_done", "id": "T2"}]}))
        self.ok("define", "update", "--name", "old", "--file", str(actions))
        self.assertIn("Use stdlib only", (ws / "han" / "decisions.md").read_text())
        self.assertNotIn("Use stdlib only", (ws / "han" / "scope.md").read_text())
        self.ok("phase", "--name", "old", "--to", "done")
        out = self.ok("cycle", "--name", "old", "--title", "r1")
        self.assertEqual((out["cycle"], out["stage"]), (2, "draft"))
        self.assertTrue((ws / "han/archive/2026-01-02-r1/scope.md").is_file())
        self.assertIn("Use stdlib only", (ws / "han" / "decisions.md").read_text())
        self.assertIn("## Current state", (ws / "han" / "scope.md").read_text())
        self.assertEqual(self.tree(proj), before)

    def test_inside_mode_still_works(self):
        proj = self.repo()
        r = self.ok("adopt", "--path", str(proj), "--name", "old", "--docs", "inside")
        self.assertEqual((r["docs_mode"], r["docs_dir"]), ("inside", str(proj / "han")))
        self.assertTrue((proj / "han" / "brief.md").is_file())
        self.assertIn("han:start", (proj / "CLAUDE.md").read_text())
        self.assertFalse((self.ws_dir / "old").exists())

    def test_git_init_applies_to_the_project_only_when_asked(self):
        proj = self.repo(git=False)
        err = self.run_han("adopt", "--path", str(proj), "--name", "old")
        self.assertEqual(err[0], 2)
        self.assertFalse((proj / ".git").exists())
        self.assertFalse((self.ws_dir / "old").exists())
        self.ok("adopt", "--path", str(proj), "--name", "old", "--git-init")
        self.assertTrue((proj / ".git").is_dir())
        self.assertFalse((proj / "han").exists())

    def test_workspace_must_not_exist_non_empty_and_rollback_removes_it(self):
        proj = self.repo()
        (self.ws_dir / "old").mkdir(parents=True)
        (self.ws_dir / "old" / "x").write_text("keep")
        code, _, err = self.run_han("adopt", "--path", str(proj), "--name", "old")
        self.assertEqual(code, 1)
        self.assertIn("not empty", err)
        self.assertEqual((self.ws_dir / "old" / "x").read_text(), "keep")
        (self.ws_dir / "old" / "x").unlink()
        before = self.tree(proj)
        with mock.patch.object(han, "detect_platforms", side_effect=han.Fail("boom")):
            self.assertEqual(self.run_han("adopt", "--path", str(proj), "--name", "old")[0], 1)
        self.assertEqual(self.tree(proj), before)
        self.assertEqual(list((self.ws_dir / "old").iterdir()), [])
        shutil.rmtree(self.ws_dir)
        with mock.patch.object(han, "detect_platforms", side_effect=han.Fail("boom")):
            self.assertEqual(self.run_han("adopt", "--path", str(proj), "--name", "old")[0], 1)
        self.assertFalse((self.ws_dir / "old").exists())
        self.assertEqual(self.ok("list"), [])

    def test_workspaces_dir_setting(self):
        other = self.tmp / "elsewhere-ws"
        self.ok("config", "set", "workspaces_dir", str(other))
        proj = self.repo()
        self.ok("adopt", "--path", str(proj), "--name", "old", "--method", "quick")
        self.assertTrue((other / "old" / "han" / "scope.md").is_file())
        self.assertEqual(self.run_han("config", "set", "workspaces_dir", "relative/path")[0], 1)

    def test_workspace_may_not_overlap_the_project(self):
        proj = self.repo()
        code, _, err = self.run_han("config", "set", "workspaces_dir", str(proj / "ws"))
        self.assertEqual(code, 1)
        self.assertIn("overlaps", err)
        self.assertNotIn("workspaces_dir", self.ok("config", "get"))

    def test_detach_keeps_the_workspace_and_says_where(self):
        proj = self.repo()
        before = self.tree(proj)
        self.ok("adopt", "--path", str(proj), "--name", "old")
        r = self.ok("detach", "--name", "old")
        self.assertEqual(r["docs_base"], str(self.ws_dir / "old"))
        self.assertIn(str(self.ws_dir / "old"), r["message"])
        self.assertTrue((self.ws_dir / "old" / "han" / "brief.md").is_file())
        self.assertEqual(self.tree(proj), before)
        self.assertEqual(self.ok("list"), [])

    def test_new_is_unchanged_and_inside(self):
        r = self.ok("new", "--name", "mine", "--root", "personal")
        proj = Path(r["path"])
        self.assertEqual((r["docs_mode"], r["docs_base"], r["docs_dir"]), ("inside", str(proj), str(proj / "han")))
        self.assertTrue((proj / "han" / "brief.md").is_file())
        self.assertFalse((self.ws_dir).exists())
        w = self.ok("where", "--cwd", str(proj))
        self.assertEqual((w["docs_base"], w["docs_dir"]), (str(proj), str(proj / "han")))

    def test_old_entries_without_docs_read_as_inside(self):
        proj = Path(self.ok("new", "--name", "mine", "--root", "personal")["path"])
        projects = json.loads((self.home / "projects.json").read_text())
        for p in projects:
            for k in ("docs", "docs_base", "cycle", "cycles"):
                p.pop(k, None)
        (self.home / "projects.json").write_text(json.dumps(projects))
        w = self.ok("where", "--cwd", str(proj))
        self.assertEqual((w["docs"], w["docs_base"], w["cycle"]), ("inside", str(proj), 1))
        self.assertEqual(self.ok("define", "report", "--name", "mine")["stage"], "idea")
        self.decide("mine")
        self.assertIn("Use stdlib only", (proj / "han" / "decisions.md").read_text())

    def test_context_names_the_workspace(self):
        proj = self.repo()
        self.ok("adopt", "--path", str(proj), "--name", "old")
        code, o, _ = self.run_han("context", "--cwd", str(proj))
        self.assertIn(str(self.ws_dir / "old"), o)


class LegacyMethodRequests(Base):
    """A method that ignores `docs_base` (written before 0.5) keeps working for projects with documents inside."""

    def test_old_method_works_inside_and_without_docs_base_in_the_request(self):
        self.use_fake_method()
        with mock.patch.dict(os.environ, {"FAKE_MODE": "legacy"}):
            r = self.ok("new", "--name", "mine", "--root", "personal")
            proj = Path(r["path"])
            self.assertTrue((proj / "han" / "fake.md").is_file())
            self.assertEqual(self.ok("define", "report", "--name", "mine")["stage"], "draft")
            inp = json.loads(sorted((proj / "han" / "runs").glob("*/define-scaffold/input.json"))[0].read_text())
            self.assertEqual(inp["docs_base"], str(proj))

    def test_a_request_without_docs_base_is_valid_for_the_methods(self):
        base = {"contract": "define-report-request/v1", "project": "/tmp/p"}
        self.assertEqual(han.validate_define_contract("define-report-request/v1", base), [])
        self.assertTrue(han.validate_define_contract("define-report-request/v1", {**base, "docs_base": "rel"}))
        self.assertEqual(han.validate_define_contract("define-report-request/v1", {**base, "docs_base": "/tmp/w"}), [])

    def test_builtin_methods_default_docs_base_to_the_project(self):
        for name, extra in (("spec", {}), ("quick", {})):
            mod = REPO / "modules" / name / "tools" / "method.py"
            proj = self.tmp / name
            proj.mkdir()
            inp, out = self.tmp / f"{name}-in.json", self.tmp / f"{name}-out.json"
            inp.write_text(json.dumps({"contract": "define-scaffold/v1", "project": str(proj), "name": "d", "language": "en",
                                       "lane": "standard", "kind": "personal"}))
            r = subprocess.run([sys.executable, str(mod), "scaffold", "--project", str(proj), "--input", str(inp),
                                "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((proj / "han").is_dir())


def tree_hash(proj):
    res = {}
    for dirpath, dirs, files in os.walk(proj):
        for f in files:
            path = Path(dirpath) / f
            res[str(path.relative_to(proj))] = hashlib.sha256(path.read_bytes()).hexdigest() if not path.is_symlink() else "link"
        for d in dirs:
            res[str((Path(dirpath) / d).relative_to(proj)) + "/"] = ""
    return res


class ReviewFixes05(AdoptBase):
    """Findings of the independent review of Han 0.5."""

    def setUp(self):
        super().setUp()
        self.ws_dir = self.home / "workspaces"

    def outside(self, path, *extra, name="old"):
        return self.ok("adopt", "--path", str(path), "--name", name, "--docs", "outside", *extra)

    def finish(self, name, phase="done"):
        projects = json.loads((self.home / "projects.json").read_text())
        for p in projects:
            if p["name"] == name:
                p["phase"] = phase
        (self.home / "projects.json").write_text(json.dumps(projects))

    # B1
    def test_b1_method_without_docs_base_flag_is_refused_outside(self):
        self.use_fake_method("legacy", docs_base=False)
        proj = self.make_repo()
        before = tree_hash(proj)
        code, _, err = self.run_han("adopt", "--path", str(proj), "--name", "old", "--docs", "outside")
        self.assertEqual(code, 1)
        self.assertIn("docs_base", err)
        self.assertEqual(tree_hash(proj), before)
        self.assertFalse((self.ws_dir / "old").exists())
        self.adopt(proj)  # inside still works for it
        self.assertTrue((proj / "han").is_dir())

    def test_b1_cycle_refuses_a_method_without_the_flag_for_outside_projects(self):
        self.use_fake_method("legacy", docs_base=False)
        self.make_project("demo", phase="done", method="legacy", docs="outside", docs_base=str(self.tmp / "ws-demo"))
        (self.tmp / "ws-demo").mkdir()
        code, _, err = self.run_han("cycle", "--name", "demo", "--title", "x")
        self.assertEqual(code, 1)
        self.assertIn("docs_base", err)

    def test_b1_a_method_that_leaks_into_the_project_is_caught_and_only_new_entries_removed(self):
        proj = self.make_repo()
        before = tree_hash(proj)
        with mock.patch.dict(os.environ, {"FAKE_MODE": "legacy"}):
            code, _, err = self.run_han("adopt", "--path", str(proj), "--name", "old", "--docs", "outside")
        self.assertEqual(code, 1)
        self.assertIn("wrote into the project", err)
        self.assertEqual(tree_hash(proj), before)
        self.assertFalse((self.ws_dir / "old").exists())
        self.assertEqual(self.ok("list"), [])

    def test_b1_cycle_leak_is_caught_and_rolled_back(self):
        proj = self.make_repo()
        self.outside(proj)
        ws = self.ws_dir / "old"
        (ws / "han" / "fake.md").write_text("precious\n")
        self.finish("old")
        before = tree_hash(proj)
        with mock.patch.dict(os.environ, {"FAKE_MODE": "legacy"}):
            code, _, err = self.run_han("cycle", "--name", "old", "--title", "x")
        self.assertEqual(code, 1)
        self.assertIn("wrote into the project", err)
        self.assertEqual(tree_hash(proj), before)
        self.assertEqual((ws / "han" / "fake.md").read_text(), "precious\n")
        self.assertFalse((ws / "han" / "archive").exists())
        self.assertEqual(self.entry("old")["cycle"], 1)

    def test_b1_manifest_flag_must_be_a_boolean(self):
        self.assertTrue(han.validate_slot_entry({**fake_define_manifest()["slots"][0], "docs_base": "yes"}))
        self.assertEqual(han.validate_slot_entry(fake_define_manifest()["slots"][0]), [])

    # B2
    def test_b2_git_init_over_a_broken_git_is_refused_and_the_git_survives(self):
        proj = self.make_repo(git=False)
        (proj / ".git").mkdir()
        (proj / ".git" / "precious").write_text("x")
        for docs in ("outside", "inside"):
            code, _, err = self.run_han("adopt", "--path", str(proj), "--name", "old", "--git-init", "--docs", docs)
            self.assertEqual(code, 2)
            self.assertIn("repair it yourself", err)
            self.assertEqual((proj / ".git" / "precious").read_text(), "x")
        gitfile = self.make_repo(self.roots / "p" / "gf", git=False)
        (gitfile / ".git").write_text("gitdir: /nowhere\n")
        code, _, err = self.run_han("adopt", "--path", str(gitfile), "--name", "gf", "--git-init")
        self.assertEqual(code, 2)
        self.assertEqual((gitfile / ".git").read_text(), "gitdir: /nowhere\n")

    # B3
    def test_b3_report_and_guide_name_the_documents_folder(self):
        proj = self.make_repo()
        self.outside(proj)
        ws = self.ws_dir / "old"
        rep = self.ok("define", "report", "--name", "old")
        self.assertEqual((rep["docs_dir"], rep["docs_base"]), (str(ws / "han"), str(ws)))
        guide = self.ok("define", "guide", "--name", "old")
        self.assertEqual(guide["docs_dir"], str(ws / "han"))
        inside = self.make_repo(self.roots / "p" / "in")
        self.adopt(inside, name="in")
        self.assertEqual(self.ok("define", "report", "--name", "in")["docs_dir"], str(inside / "han"))

    # S1
    def test_s1_interrupts_roll_back(self):
        for exc in (KeyboardInterrupt, SystemExit):
            for docs in ("outside", "inside"):
                with self.subTest(exc=exc.__name__, docs=docs):
                    proj = self.make_repo(self.roots / "p" / f"{exc.__name__}-{docs}")
                    before = tree_hash(proj)
                    with mock.patch.object(han, "detect_platforms", side_effect=exc()):
                        with self.assertRaises(exc):
                            self.run_han("adopt", "--path", str(proj), "--name", "x", "--docs", docs)
                    self.assertEqual(tree_hash(proj), before)
                    self.assertFalse((self.ws_dir / "x").exists())
                    self.assertEqual(self.ok("list"), [])

    def test_s1_interrupt_during_cycle_restores_the_moves(self):
        proj = self.make_repo()
        self.outside(proj)
        ws = self.ws_dir / "old"
        (ws / "han" / "fake.md").write_text("precious\n")
        self.finish("old")
        real = han.define_report
        calls = []

        def flaky(*a, **k):
            calls.append(1)
            if len(calls) > 1:
                raise KeyboardInterrupt()
            return real(*a, **k)
        with mock.patch.object(han, "define_report", flaky):
            with self.assertRaises(KeyboardInterrupt):
                self.run_han("cycle", "--name", "old", "--title", "x")
        self.assertEqual((ws / "han" / "fake.md").read_text(), "precious\n")
        self.assertFalse((ws / "han" / "archive").exists())

    # S2
    def test_s2_marker_lookalikes_are_refused(self):
        cases = [(".gitignore", b"build/\n# han:startup\n"),
                 ("CLAUDE.md", b"We use <!-- han:start --> markers in docs.\n"),
                 ("CLAUDE.md", b"<!-- han:start -->\nx\n<!-- han:end -->\n\n<!-- han:start -->\ny\n<!-- han:end -->\n"),
                 ("CLAUDE.md", b"<!-- han:end -->\n<!-- han:start -->\n")]
        for i, (fname, content) in enumerate(cases):
            with self.subTest(i=i):
                proj = self.make_repo(self.roots / "p" / f"m{i}", claude=False, ignore=False)
                (proj / fname).write_bytes(content)
                before = tree_hash(proj)
                code, _, err = self.run_han("adopt", "--path", str(proj), "--name", f"m{i}", "--docs", "inside")
                self.assertEqual(code, 1, err)
                self.assertEqual(tree_hash(proj), before)

    # S3
    def test_s3_symlinked_files_are_refused(self):
        proj = self.make_repo(claude=False, ignore=False)
        target = self.tmp / "elsewhere.md"
        target.write_bytes(b"outside\n")
        (proj / "CLAUDE.md").symlink_to(target)
        code, _, err = self.run_han("adopt", "--path", str(proj), "--name", "old", "--docs", "inside")
        self.assertEqual(code, 1)
        self.assertIn("symbolic link", err)
        self.assertEqual(target.read_bytes(), b"outside\n")
        self.assertFalse((proj / "han").exists())

    # S4
    def test_s4_containment_ignores_case_where_the_filesystem_does(self):
        with mock.patch.object(han.sys, "platform", "darwin"):
            self.assertTrue(han.within(self.tmp / "ProJ" / "Sub", self.tmp / "proj"))
            self.assertTrue(han.within(self.tmp / "PROJ", self.tmp / "proj"))
            self.assertFalse(han.within(self.tmp / "proj2", self.tmp / "proj"))
        with mock.patch.object(han.sys, "platform", "linux"):
            self.assertFalse(han.within(self.tmp / "PROJ", self.tmp / "proj"))

    @unittest.skipUnless(sys.platform == "darwin", "needs a case-insensitive filesystem")
    def test_s4_duplicate_adopt_with_another_case_is_refused(self):
        proj = self.make_repo(self.roots / "p" / "CaseProj")
        self.adopt(proj, name="one")
        twin = self.roots / "p" / "caseproj"
        if not twin.exists():
            self.skipTest("case-sensitive filesystem")
        err = self.adopt_fails(twin, name="two")
        self.assertIn("registered project", err)
        self.assertEqual(self.ok("where", "--cwd", str(twin))["name"], "one")

    # S5
    def test_s5_hans_own_folders_cannot_be_adopted_or_overlapped(self):
        proj = self.make_repo()
        self.outside(proj)
        ws = self.ws_dir / "old"
        for folder in (ws, ws / "han", self.ws_dir, self.home):
            err = self.adopt_fails(folder, "--kind", "personal", name="other", code=1)
            self.assertTrue("overlaps" in err or "inside" in err or "registered" in err, err)
        code, _, err = self.run_han("config", "set", "workspaces_dir", str(self.roots / "p"))
        self.assertEqual(code, 1)
        code, _, err = self.run_han("config", "set", "workspaces_dir", str(self.tmp))
        self.assertEqual(code, 1)
        self.assertIn("overlaps", err)

    def test_s5_symlinked_workspace_is_refused(self):
        proj = self.make_repo()
        real = self.tmp / "realws"
        real.mkdir()
        self.ws_dir.mkdir(parents=True)
        (self.ws_dir / "old").symlink_to(real)
        code, _, err = self.run_han("adopt", "--path", str(proj), "--name", "old")
        self.assertEqual(code, 1)
        self.assertIn("symbolic link", err)
        self.assertEqual(list(real.iterdir()), [])

    def test_s5_workspace_inside_another_projects_folder_is_refused(self):
        proj = self.make_repo()
        other = self.make_repo(self.roots / "p" / "other")
        self.ok("config", "set", "workspaces_dir", str(self.tmp / "wsx"))
        self.adopt(other, name="other")
        self.ok("config", "set", "workspaces_dir", str(self.tmp / "wsy"))
        projects = json.loads((self.home / "projects.json").read_text())
        cfg = json.loads((self.home / "config.json").read_text())
        cfg["workspaces_dir"] = str(other / "inner")
        (self.home / "config.json").write_text(json.dumps(cfg))
        code, _, err = self.run_han("adopt", "--path", str(proj), "--name", "old", "--docs", "outside")
        self.assertEqual(code, 1)
        self.assertIn("overlaps", err)
        self.assertFalse((other / "inner").exists())

    # S7
    def test_s7_decisions_log_continues_for_a_method_whose_decisions_are_its_how_document(self):
        self.use_fake_method("hows", decisions_is_how=True) if False else None
        with mock.patch.object(han, "BUILTIN_MODULES_DIR", REPO / "modules"), \
                mock.patch.object(han, "TEMPLATES_DIR", REPO / "templates"):
            proj = self.make_repo()
            self.outside(proj, "--method", "quick")
            ws = self.ws_dir / "old"
            # a project from before 0.5: the decisions are lines in the document's Notes, no decisions log yet
            scope = EndToEndQuick.SCOPE.replace("## Notes\n", "## Notes\n- 2025-12-01: Keep it small\n  Because reasons.\n")
            (ws / "han" / "scope.md").write_text(scope, encoding="utf-8")
            (ws / "han" / "decisions.md").unlink(missing_ok=True)
            self.finish("old")
            self.ok("cycle", "--name", "old", "--title", "one")
            text = (ws / "han" / "decisions.md").read_text()
            self.assertIn("## 2025-12-01 - Keep it small\nBecause reasons.", text)
            self.assertTrue((ws / "han/archive/2026-01-02-one/scope.md").is_file())
            actions = self.tmp / "a.json"
            actions.write_text(json.dumps({"actions": [{"type": "decision", "text": "Second cycle choice"}]}))
            self.ok("define", "update", "--name", "old", "--file", str(actions))
            self.assertIn("Second cycle choice", (ws / "han" / "decisions.md").read_text())
            self.assertNotIn("Second cycle choice", (ws / "han" / "scope.md").read_text())
            self.finish("old")
            with mock.patch.dict(os.environ, {"HAN_TODAY": "2026-03-01"}):
                self.ok("cycle", "--name", "old", "--title", "two")
            final = (ws / "han" / "decisions.md").read_text()
            self.assertIn("Keep it small", final)
            self.assertIn("Second cycle choice", final)
            self.assertFalse((ws / "han/archive/2026-03-01-two/decisions.md").exists())

    # S8
    def test_s8_workspace_commits_after_adopt_and_cycle_without_attribution(self):
        self.ok("config", "set", "policies.personal.git_email", "me@example.com")
        proj = self.make_repo()
        self.outside(proj)
        ws = self.ws_dir / "old"
        log = subprocess.run(["git", "-C", str(ws), "log", "--format=%ae|%B"], capture_output=True, text=True).stdout
        self.assertIn("me@example.com|Han: adopt old", log)
        self.assertNotIn("Claude", log)
        self.assertNotIn("Co-Authored", log)
        files = subprocess.run(["git", "-C", str(ws), "ls-files"], capture_output=True, text=True).stdout.split()
        self.assertIn("han/fake.md", files)
        self.assertNotIn("han/runs", " ".join(files))
        self.finish("old")
        self.ok("cycle", "--name", "old", "--title", "one")
        files = subprocess.run(["git", "-C", str(ws), "ls-files"], capture_output=True, text=True).stdout.split()
        self.assertIn("han/archive/2026-01-02-one/fake.md", files)
        count = subprocess.run(["git", "-C", str(ws), "rev-list", "--count", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(count, "2")
        status = subprocess.run(["git", "-C", str(ws), "status", "--porcelain"], capture_output=True, text=True).stdout
        self.assertEqual(status.strip(), "")

    # N1
    def test_n1_a_file_changed_during_adopt_is_not_overwritten(self):
        proj = self.make_repo()
        real = han.put_block

        def racing(text, markers, body, label="file"):
            if label == ".gitignore":
                (proj / "CLAUDE.md").write_bytes(b"edited meanwhile\n")
            return real(text, markers, body, label)
        with mock.patch.object(han, "put_block", racing):
            err = self.adopt_fails(proj)
        self.assertIn("changed while", err)
        self.assertEqual((proj / "CLAUDE.md").read_bytes(), b"edited meanwhile\n")
        self.assertEqual((proj / ".gitignore").read_bytes(), self.IGNORE)
        self.assertFalse((proj / "han").exists())

    # N2
    def test_n2_files_without_a_trailing_newline_come_back_byte_exact(self):
        for i, body in enumerate((b"no newline at end", b"ends with blank\n\n", b"one\n")):
            with self.subTest(body=body):
                proj = self.make_repo(self.roots / "p" / f"n{i}", claude=False, ignore=False)
                (proj / "CLAUDE.md").write_bytes(body)
                (proj / ".gitignore").write_bytes(body)
                self.adopt(proj, name=f"n{i}")
                self.ok("detach", "--name", f"n{i}")
                self.assertEqual((proj / "CLAUDE.md").read_bytes(), body)
                self.assertEqual((proj / ".gitignore").read_bytes(), body)

    # N3
    def test_n3_detach_validates_both_files_before_editing_either(self):
        proj = self.make_repo()
        self.adopt(proj)
        with open(proj / ".gitignore", "ab") as f:
            f.write(b"# han:start\n")
        claude = (proj / "CLAUDE.md").read_bytes()
        code, _, err = self.run_han("detach", "--name", "old")
        self.assertEqual(code, 1)
        self.assertEqual((proj / "CLAUDE.md").read_bytes(), claude)
        self.assertEqual([p["name"] for p in self.ok("list")], ["old"])

    # N5
    def test_n5_outside_entry_without_docs_base_fails_loudly(self):
        proj = self.make_project("demo", docs="outside")
        code, _, err = self.run_han("define", "report", "--name", "demo")
        self.assertEqual(code, 2)
        self.assertIn("docs_base", err)
        self.assertFalse((proj / "han").exists())

    # N8
    def test_n8_a_failing_save_rolls_the_cycle_back(self):
        proj = self.make_repo()
        self.outside(proj)
        ws = self.ws_dir / "old"
        (ws / "han" / "fake.md").write_text("precious\n")
        self.finish("old")
        with mock.patch.object(han, "save_project", side_effect=han.Fail("disk full")):
            self.assertEqual(self.run_han("cycle", "--name", "old", "--title", "x")[0], 1)
        self.assertEqual((ws / "han" / "fake.md").read_text(), "precious\n")
        self.assertFalse((ws / "han" / "archive").exists())

    # S6 / N6 / N7 / S8 (inside) / B3: skill and guide texts
    def test_skill_and_guide_texts(self):
        build = (REPO / "skills" / "build" / "SKILL.md").read_text()
        header = build.split("---")[1]
        self.assertNotIn("Bash(git *)", header)
        self.assertNotIn("git push", header)
        self.assertNotIn("git config", header)
        for sub in ("status", "add", "commit", "switch", "branch", "rev-parse", "symbolic-ref", "log", "diff", "show"):
            self.assertIn(f"Bash(git {sub} *)", header)
            self.assertIn(f"Bash(git -C * {sub} *)", header)
        self.assertIn("Never push", build)
        self.assertIn("han/archive/", build)
        self.assertIn("develop", build)
        self.assertIn("han-<project name>-c<cycle>", build)
        idea = (REPO / "skills" / "idea" / "SKILL.md").read_text()
        self.assertIn("Bash(git rev-parse *)", idea.split("---")[1])
        self.assertNotIn('git -C "$PWD"', idea)
        rule = "relative to `docs_dir`"
        for f in ("skills/spec/SKILL.md", "skills/build/SKILL.md", "skills/idea/SKILL.md", "modules/spec/guides/idea.md",
                  "modules/spec/guides/define.md", "modules/spec/guides/build.md", "modules/quick/guides/idea.md"):
            self.assertIn(rule, (REPO / f).read_text(), f)


class ScaffoldContractFields(Base):
    def test_optional_fields_are_validated(self):
        base = {"contract": "define-scaffold/v1", "project": "/tmp/p", "name": "p", "language": "en", "lane": "x", "kind": "work"}
        self.assertEqual(han.validate_define_contract("define-scaffold/v1", base), [])
        self.assertEqual(han.validate_define_contract("define-scaffold/v1", {**base, "existing": True, "archives": ["han/archive/a"]}), [])
        self.assertTrue(han.validate_define_contract("define-scaffold/v1", {**base, "existing": "yes"}))
        self.assertTrue(han.validate_define_contract("define-scaffold/v1", {**base, "archives": ["../x"]}))
        self.assertTrue(han.validate_define_contract("define-scaffold/v1", {**base, "archives": "han/a"}))


FAKE_MODULE_PY = """\
import json, os, sys, time
mode, inp, outp = sys.argv[1:4]
d = json.load(open(inp))
od = d["out_dir"]
if mode == "sleep":
    time.sleep(30)
if mode in ("grandchild", "grandchild-ignore"):
    import subprocess
    code = "import time; time.sleep(60)"
    if mode == "grandchild-ignore":
        code = "import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); " + code
    gc = subprocess.Popen([sys.executable, "-c", code])
    open(os.path.join(od, "gc.pid"), "w").write(str(gc.pid))
    time.sleep(60)
if mode == "nowrite":
    sys.exit(0)
if d["contract"].startswith("compile"):
    apk = os.path.join(od, "app.apk")
    open(apk, "w").write("x")
    rep = {"contract": "compile-report/v1", "status": "ok", "platform": d["platform"],
           "artifacts": [{"type": "apk", "path": apk, "app_id": "com.example.app"}], "log": None, "summary": "built"}
else:
    shot = os.path.join(od, "launch.png")
    open(shot, "w").write("x")
    rep = {"contract": "verify-report/v1", "status": "pass", "platform": d["platform"],
           "device": {"id": "emulator-5556", "name": "Small", "os_version": "15"},
           "steps": [{"name": "install", "status": "pass", "detail": "ok", "duration_s": 1.5}],
           "screenshots": [shot], "crashes": [], "log": None, "summary": "launched"}
if mode == "invalid":
    rep = {"contract": "verify-report/v1", "status": "weird"}
elif mode == "wrongplatform":
    rep["platform"] = "ios"
elif mode == "outside":
    rep["screenshots"] = ["/etc/hosts"]
elif mode in ("fail", "blocked"):
    rep["status"] = mode
json.dump(rep, open(outp, "w"))
sys.exit({"fail": 1, "blocked": 3, "exit1": 1}.get(mode, 0))
"""


PY = os.path.basename(sys.executable)


class ModuleBase(Base):
    def setUp(self):
        super().setUp()
        path = os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")
        env = mock.patch.dict(os.environ, {"PATH": path})
        env.start()
        self.addCleanup(env.stop)

    def slot(self, slot="build.verify", platforms=("android",), mode="ok", **extra):
        s = {"slot": slot, "platforms": list(platforms),
             "entry": {"type": "cli", "argv": [PY, "${MODULE_ROOT}/fake.py", mode, "{input}", "{output}"]},
             "timeout_s": 60, "auto": True, "cost": "low"}
        s.update(extra)
        return s

    def make_module(self, name="fake-verify", slots=None, **top):
        d = self.tmp / "mods" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "fake.py").write_text(FAKE_MODULE_PY)
        manifest = {"schema": 1, "name": name, "version": "0.1.0", "summary": "A fake module.", "slots": slots or [self.slot()]}
        manifest.update(top)
        (d / "han-module.json").write_text(json.dumps(manifest))
        return d

    def add_module(self, *args, **kw):
        d = self.make_module(*args, **kw)
        self.ok("module", "add", "--path", str(d))
        return d

    def android_project(self, name="app", **kw):
        proj = self.make_project(name, **kw)
        self.ok("platforms", "--project", name, "--set", "android")
        return proj

    def select(self, slot="build.verify", project="app"):
        return self.ok("module", "select", "--project", project, "--slot", slot)

    def reasons(self, sel, module):
        return [r for e in sel["entries"] if e["module"] == module for r in e["reasons"]]


class ManifestValidation(ModuleBase):
    def bad(self, mutate, expect):
        d = self.make_module()
        m = json.loads((d / "han-module.json").read_text())
        mutate(m)
        (d / "han-module.json").write_text(json.dumps(m))
        self.ok("init")
        code, _, err = self.run_han("module", "add", "--path", str(d))
        self.assertEqual(code, 1, err)
        self.assertIn(expect, err)

    def test_invalid_manifests(self):
        self.bad(lambda m: m.update(schema=2), "schema must be 1")
        self.bad(lambda m: m.update(name="Bad_Name"), "name must match")
        self.bad(lambda m: m.update(version="1.0"), "version must be semver")
        self.bad(lambda m: m.update(summary=""), "summary is required")
        self.bad(lambda m: m.update(slots=[]), "slots must be a non-empty list")
        self.bad(lambda m: m["slots"][0].update(slot="build.nope"), "slot must be one of")
        self.bad(lambda m: m["slots"][0].update(platforms=["amiga"]), "platforms must be")
        self.bad(lambda m: m["slots"][0].update(platforms=[]), "platforms must be")
        self.bad(lambda m: m["slots"][0].update(os=["beos"]), "os must be")
        self.bad(lambda m: m["slots"][0].update(kinds=["both"]), "kinds must be")
        self.bad(lambda m: m["slots"][0].update(requires=[{"bin": "a/b"}]), "requires[0].bin")
        self.bad(lambda m: m["slots"][0].update(requires=[{"bin": "adb", "sdk_subdir": "../x"}]), "sdk_subdir")
        self.bad(lambda m: m["slots"][0]["entry"].update(type="http"), "entry.type must be 'cli'")
        self.bad(lambda m: m["slots"][0]["entry"].update(argv="x"), "entry.argv")
        self.bad(lambda m: m["slots"][0]["entry"]["argv"].append("{other}"), "unknown placeholder {other}")
        self.bad(lambda m: m["slots"][0]["entry"]["argv"].append("${HOME}"), "unknown placeholder ${HOME}")
        self.bad(lambda m: m["slots"][0].update(timeout_s=0), "timeout_s")
        self.bad(lambda m: m["slots"][0].update(auto="yes"), "auto must be")
        self.bad(lambda m: m["slots"][0].update(cost="free"), "cost must be")

    def test_missing_manifest_and_bad_json(self):
        self.ok("init")
        empty = self.tmp / "empty"
        empty.mkdir()
        self.assertEqual(self.run_han("module", "add", "--path", str(empty))[0], 1)
        (empty / "han-module.json").write_text("{nope")
        self.assertEqual(self.run_han("module", "add", "--path", str(empty))[0], 1)

    def test_reserved_slot_is_valid(self):
        self.ok("init")
        d = self.make_module("res", [self.slot("build.precheck")])
        self.ok("module", "add", "--path", str(d))


class MarketplacePlugins(ModuleBase):
    def setUp(self):
        super().setUp()
        self.claude = self.tmp / "claude"
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.claude)})
        env.start()
        self.addCleanup(env.stop)
        self.ok("init")

    def install(self, pid, version="0.1.0", name="fake-verify", scope="user", manifest=True, mversion=None, **top):
        """Create <cache>/<version> for the plugin and record it in installed_plugins.json."""
        if mversion:
            top["version"] = mversion
        d = self.make_module(name, **top)
        target = self.claude / "plugins" / "cache" / pid.replace("@", "/") / version
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(d, target)
        if not manifest:
            (target / "han-module.json").unlink()
        f = self.claude / "plugins" / "installed_plugins.json"
        data = json.loads(f.read_text()) if f.exists() else {"version": 2, "plugins": {}}
        data["plugins"][pid] = [{"scope": scope, "installPath": str(target), "version": version}]
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(data))
        return target

    def uninstall(self, pid):
        f = self.claude / "plugins" / "installed_plugins.json"
        data = json.loads(f.read_text())
        del data["plugins"][pid]
        f.write_text(json.dumps(data))

    def registry(self):
        return json.loads((self.home / "modules.json").read_text())

    def test_add_by_plugin_id(self):
        target = self.install("fake-verify@mk")
        r = self.ok("module", "add", "--plugin", "fake-verify@mk")
        self.assertEqual(r["plugin"], "fake-verify@mk")
        e = self.registry()[0]
        self.assertEqual((e["plugin"], e["root"]), ("fake-verify@mk", str(target.resolve())))

    def test_add_prefers_user_scope(self):
        target = self.install("fake-verify@mk")
        f = self.claude / "plugins" / "installed_plugins.json"
        data = json.loads(f.read_text())
        data["plugins"]["fake-verify@mk"].insert(0, {"scope": "project", "installPath": str(self.tmp / "elsewhere")})
        f.write_text(json.dumps(data))
        self.ok("module", "add", "--plugin", "fake-verify@mk")
        self.assertEqual(self.registry()[0]["root"], str(target.resolve()))

    def test_add_refusals(self):
        code, _, err = self.run_han("module", "add", "--plugin", "nope@mk")
        self.assertEqual(code, 2)
        self.assertIn("claude plugin install nope@mk", err)
        self.install("plain@mk", name="plain", manifest=False)
        code, _, err = self.run_han("module", "add", "--plugin", "plain@mk")
        self.assertEqual(code, 2)
        self.assertIn("not found", err)
        self.assertEqual(self.run_han("module", "add", "--plugin", "bad id")[0], 2)
        self.assertEqual(self.run_han("module", "add", "--plugin", "a@b", "--path", str(self.tmp))[0], 2)
        self.assertEqual(self.run_han("module", "add")[0], 2)
        self.assertEqual(self.registry(), [])

    def test_refresh_after_version_change(self):
        old = self.install("fake-verify@mk", version="0.1.0")
        self.ok("module", "add", "--plugin", "fake-verify@mk")
        new = self.install("fake-verify@mk", version="0.2.0", mversion="0.2.0")
        lst = self.ok("module", "list")
        self.assertFalse(lst[0]["stale"], lst[0]["stale_reason"])
        self.assertEqual((lst[0]["version"], lst[0]["root"]), ("0.2.0", str(new.resolve())))
        e = self.registry()[0]
        self.assertEqual((e["root"], e["version"], e["refreshed"]), (str(new.resolve()), "0.2.0", "2026-01-02"))
        self.assertEqual(e["manifest"]["version"], "0.2.0")
        self.assertNotIn("_plugin_stale", e)
        self.assertNotEqual(str(old.resolve()), e["root"])

    def test_stale_after_uninstall_and_invalid_update(self):
        self.install("fake-verify@mk")
        self.ok("module", "add", "--plugin", "fake-verify@mk")
        self.uninstall("fake-verify@mk")
        row = self.ok("module", "list")[0]
        self.assertTrue(row["stale"])
        self.assertIn("fake-verify@mk", row["stale_reason"])
        self.assertIn("claude plugin install fake-verify@mk", row["stale_reason"])
        self.assertNotIn("_plugin_stale", self.registry()[0])
        new = self.install("fake-verify@mk", version="0.3.0")
        (new / "han-module.json").write_text("{nope")
        row = self.ok("module", "list")[0]
        self.assertTrue(row["stale"])
        self.assertEqual(self.registry()[0]["version"], "0.1.0")
        self.install("fake-verify@mk", version="0.4.0")
        self.assertFalse(self.ok("module", "list")[0]["stale"])

    def test_path_entries_keep_old_behaviour(self):
        d = self.add_module()
        self.assertNotIn("plugin", self.registry()[0])
        self.assertFalse(self.ok("module", "list")[0]["stale"])
        m = json.loads((d / "han-module.json").read_text())
        m["version"] = "0.9.0"
        (d / "han-module.json").write_text(json.dumps(m))
        row = self.ok("module", "list")[0]
        self.assertTrue(row["stale"])
        self.assertIn("module add --path", row["slots"][0]["missing"][0])
        self.assertEqual(self.registry()[0]["version"], "0.1.0")

    def test_discover_flags_a_folder_registration_of_the_same_module(self):
        self.add_module()
        self.install("fake-verify@mk")
        row = self.ok("module", "discover")["installed"][0]
        self.assertFalse(row["registered"])
        self.assertTrue(row["registered_by_path"])
        self.ok("module", "add", "--plugin", "fake-verify@mk")
        row = self.ok("module", "discover")["installed"][0]
        self.assertTrue(row["registered"])
        self.assertNotIn("registered_by_path", row)

    def market(self, name, plugins):
        d = self.claude / "plugins" / "marketplaces" / name / ".claude-plugin"
        d.mkdir(parents=True)
        (d / "marketplace.json").write_text(json.dumps({"name": name, "plugins": plugins}))

    def test_discover(self):
        self.install("fake-verify@mk")
        self.install("other-mod@mk", name="other-mod")
        self.install("plain@mk", name="plain", manifest=False)
        self.ok("module", "add", "--plugin", "fake-verify@mk")
        self.market("mk", [
            {"name": "fake-verify", "category": "han-module", "description": "installed already"},
            {"name": "cat-mod", "category": "han-module", "description": "by category"},
            {"name": "kw-mod", "category": "tools", "keywords": ["x", "han-module"], "description": "by keyword"},
            {"name": "unrelated", "category": "tools", "keywords": ["x"]},
        ])
        r = self.ok("module", "discover")
        self.assertEqual({i["id"]: i["registered"] for i in r["installed"]},
                         {"fake-verify@mk": True, "other-mod@mk": False})
        other = next(i for i in r["installed"] if i["id"] == "other-mod@mk")
        self.assertEqual((other["version"], other["add"]), ("0.1.0", "/han:modules add --plugin other-mod@mk"))
        self.assertEqual({a["id"] for a in r["available"]}, {"cat-mod@mk", "kw-mod@mk"})
        a = next(a for a in r["available"] if a["id"] == "kw-mod@mk")
        self.assertEqual((a["description"], a["install"]), ("by keyword", "claude plugin install kw-mod@mk --scope user"))

    def test_discover_with_nothing_or_odd_shapes(self):
        self.assertEqual(self.ok("module", "discover"), {"installed": [], "available": []})
        plug = self.claude / "plugins"
        plug.mkdir(parents=True)
        for body in ("{nope", "[]", '{"plugins": []}', '{"plugins": {"a@b": "x", "c@d": [1, {"installPath": 5}], "e@f": [{}]}}'):
            (plug / "installed_plugins.json").write_text(body)
            self.assertEqual(self.ok("module", "discover"), {"installed": [], "available": []})
        for name, body in (("m1", "{nope"), ("m2", "[]"), ("m3", '{"plugins": "x"}'),
                           ("m4", '{"plugins": [1, null, {"name": 3}, {"name": "ok", "keywords": "han-module"}, '
                                  '{"name": "fine", "category": "han-module", "description": 7}]}')):
            self.market(name, [])
            (plug / "marketplaces" / name / ".claude-plugin" / "marketplace.json").write_text(body)
        (plug / "marketplaces" / "m5").mkdir()
        r = self.ok("module", "discover")
        self.assertEqual(r["available"], [{"id": "fine@m4", "description": "",
                                           "install": "claude plugin install fine@m4 --scope user"}])


class Registry(ModuleBase):
    def test_add_list_remove(self):
        self.ok("init")
        self.assertEqual((self.home / "modules.json").read_text().strip(), "[]")
        d = self.make_module(slots=[self.slot(os=[han.current_os()])])
        r = self.ok("module", "add", "--path", str(d))
        self.assertFalse(r["replaced"])
        stored = json.loads((self.home / "modules.json").read_text())[0]
        self.assertEqual(stored["root"], str(d.resolve()))
        self.assertEqual(stored["manifest"]["slots"][0]["entry"]["argv"][1], "${MODULE_ROOT}/fake.py")
        self.assertTrue(self.ok("module", "add", "--path", str(d))["replaced"])
        lst = self.ok("module", "list")
        self.assertEqual([m["name"] for m in lst], ["fake-verify"])
        self.assertTrue(lst[0]["slots"][0]["available"])
        self.ok("module", "remove", "--name", "fake-verify")
        self.assertEqual(self.ok("module", "list"), [])
        self.assertEqual(self.run_han("module", "remove", "--name", "fake-verify")[0], 1)
        self.assertEqual(self.run_han("module", "remove")[0], 2)

    def test_list_without_modules_file(self):
        self.ok("init")
        (self.home / "modules.json").unlink()
        self.assertEqual(self.ok("module", "list"), [])

    def test_requirement_missing_is_unavailable_with_hint(self):
        self.ok("init")
        req = [{"bin": "han-no-such-tool-xyz", "hint": "Install the thing"}]
        self.add_module(slots=[self.slot(requires=req)])
        slot = self.ok("module", "list")[0]["slots"][0]
        self.assertFalse(slot["available"])
        self.assertEqual(slot["missing"], ["missing requirement: han-no-such-tool-xyz (Install the thing)"])

    def test_requirement_lookup_path_and_sdk(self):
        self.ok("init")
        sdk = self.tmp / "sdk"
        (sdk / "emulator").mkdir(parents=True)
        tool = sdk / "emulator" / "han-fake-emu"
        tool.write_text("#!/bin/sh\n")
        tool.chmod(0o755)
        self.add_module(slots=[self.slot(requires=[{"bin": "han-fake-emu", "sdk_subdir": "emulator", "hint": "h"}])])
        avail = lambda: self.ok("module", "list")[0]["slots"][0]["available"]
        clean = {"ANDROID_HOME": "", "ANDROID_SDK_ROOT": "", "HOME": str(self.tmp / "nohome")}
        with mock.patch.dict(os.environ, clean):
            self.assertFalse(avail())
        with mock.patch.dict(os.environ, {**clean, "ANDROID_HOME": str(sdk)}):
            self.assertTrue(avail())
        with mock.patch.dict(os.environ, {**clean, "ANDROID_SDK_ROOT": str(sdk)}):
            self.assertTrue(avail())
        with mock.patch.dict(os.environ, {**clean, "PATH": str(sdk / "emulator") + os.pathsep + os.environ["PATH"]}):
            self.assertTrue(avail())
        home = self.tmp / "machome"
        (home / "Library" / "Android").mkdir(parents=True)
        shutil.copytree(sdk, home / "Library" / "Android" / "sdk")
        with mock.patch.dict(os.environ, {**clean, "HOME": str(home)}), mock.patch.object(sys, "platform", "darwin"):
            self.assertTrue(avail())
        with mock.patch.dict(os.environ, {**clean, "HOME": str(home)}), mock.patch.object(sys, "platform", "linux"):
            self.assertFalse(avail())

    def test_check_manifest_and_report(self):
        self.ok("init")
        d = self.add_module()
        r = self.ok("module", "check", "--name", "fake-verify")
        self.assertTrue(r["valid"])
        good = self.tmp / "good.json"
        good.write_text(json.dumps(VERIFY_REPORT))
        r = self.ok("module", "check", "--name", "fake-verify", "--report", str(good), "--slot", "build.verify")
        self.assertTrue(r["report"]["ok"])
        bad = self.tmp / "bad.json"
        bad.write_text(json.dumps({**VERIFY_REPORT, "status": "great"}))
        code, o, _ = self.run_han("module", "check", "--name", "fake-verify", "--report", str(bad), "--slot", "build.verify")
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(o)["report"]["ok"])
        self.assertEqual(self.run_han("module", "check", "--name", "fake-verify", "--report", str(good))[0], 2)
        (d / "han-module.json").write_text(json.dumps({"schema": 9}))
        code, o, _ = self.run_han("module", "check", "--name", "fake-verify")
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(o)["valid"])
        self.assertEqual(self.run_han("module", "check", "--name", "nope")[0], 1)


VERIFY_REPORT = {
    "contract": "verify-report/v1", "status": "pass", "platform": "android",
    "device": {"id": "emulator-5556", "name": "Small", "os_version": "15"},
    "steps": [{"name": "install", "status": "pass", "detail": "ok", "duration_s": 1.5}],
    "screenshots": ["/abs/launch.png"], "crashes": [],
    "log": "/abs/module.log", "summary": "Installed.",
}
COMPILE_REPORT = {"contract": "compile-report/v1", "status": "ok", "platform": "android",
                  "artifacts": [{"type": "apk", "path": "/abs/app.apk", "app_id": "com.example"}], "log": None, "summary": "built"}
COMPILE_INPUT = {"contract": "compile-input/v1", "project": "/abs/p", "platform": "android", "out_dir": "/abs/p/han/runs/r/x", "variant": None}
VERIFY_INPUT = {"contract": "verify-input/v1", "project": "/abs/p", "platform": "android", "out_dir": "/abs/p/han/runs/r/x",
                "artifacts": [{"type": "apk", "path": "/abs/app.apk", "app_id": "com.example"}],
                "launch": {"activity": None, "deeplink": None}, "settle_s": 5}


class Contracts(ModuleBase):
    def validate(self, name, obj):
        f = self.tmp / "c.json"
        f.write_text(json.dumps(obj))
        code, o, _ = self.run_han("contract", "validate", "--contract", name, "--file", str(f))
        return code, json.loads(o)

    def test_valid_samples(self):
        for name, obj in (("compile-input/v1", COMPILE_INPUT), ("compile-report/v1", COMPILE_REPORT),
                          ("verify-input/v1", VERIFY_INPUT), ("verify-report/v1", VERIFY_REPORT)):
            code, res = self.validate(name, obj)
            self.assertEqual((code, res["errors"]), (0, []), name)

    def test_invalid_samples(self):
        cases = [
            ("compile-input/v1", {**COMPILE_INPUT, "platform": "amiga"}, "platform"),
            ("compile-input/v1", {**COMPILE_INPUT, "out_dir": "rel"}, "out_dir"),
            ("compile-input/v1", {**COMPILE_INPUT, "contract": "x/v1"}, "contract must be"),
            ("compile-report/v1", {**COMPILE_REPORT, "status": "pass"}, "status"),
            ("compile-report/v1", {**COMPILE_REPORT, "artifacts": [{"type": "zip", "path": "/a"}]}, "artifacts[0].type"),
            ("compile-report/v1", {**COMPILE_REPORT, "artifacts": [{"type": "apk", "path": "rel.apk"}]}, "absolute"),
            ("compile-report/v1", {k: v for k, v in COMPILE_REPORT.items() if k != "summary"}, "summary"),
            ("verify-input/v1", {**VERIFY_INPUT, "settle_s": -1}, "settle_s"),
            ("verify-input/v1", {**VERIFY_INPUT, "launch": None}, "launch"),
            ("verify-report/v1", {**VERIFY_REPORT, "status": "ok"}, "status"),
            ("verify-report/v1", {**VERIFY_REPORT, "steps": [{"name": "x", "status": "maybe"}]}, "steps[0]"),
            ("verify-report/v1", {**VERIFY_REPORT, "screenshots": ["rel.png"]}, "screenshots[0]"),
            ("verify-report/v1", {**VERIFY_REPORT, "crashes": [{"type": "crash"}]}, "crashes[0]"),
            ("verify-report/v1", [], "JSON object"),
        ]
        for name, obj, want in cases:
            code, res = self.validate(name, obj)
            self.assertEqual(code, 1, (name, want))
            self.assertTrue(any(want in e for e in res["errors"]), (want, res))

    def test_unknown_contract_and_missing_file(self):
        f = self.tmp / "c.json"
        f.write_text("{}")
        self.assertEqual(self.run_han("contract", "validate", "--contract", "nope/v1", "--file", str(f))[0], 1)
        self.assertEqual(self.run_han("contract", "validate", "--contract", "verify-report/v1", "--file", str(self.tmp / "x"))[0], 1)


class PlatformDetection(ModuleBase):
    def detect(self, files, name="det"):
        proj = self.make_project(name)
        for rel, text in files.items():
            f = proj / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        return self.ok("platforms", "--project", name)["platforms"]

    def test_android(self):
        self.assertEqual(self.detect({"app/src/main/AndroidManifest.xml": "<manifest/>"}), ["android"])
        self.assertEqual(self.detect({"app/build.gradle.kts": 'plugins { id("com.android.application") }'}, "b"), ["android"])
        self.assertEqual(self.detect({"lib/build.gradle": "apply plugin: 'com.android.library'"}, "c"), ["android"])
        self.assertEqual(self.detect({"build.gradle": "apply plugin: 'java'"}, "d"), [])

    def test_ios(self):
        self.assertEqual(self.detect({"App.xcodeproj/project.pbxproj": ""}), ["ios"])
        self.assertEqual(self.detect({"App.xcworkspace/contents.xcworkspacedata": ""}, "b"), ["ios"])
        self.assertEqual(self.detect({"Package.swift": "platforms: [.iOS(.v16)]"}, "c"), ["ios"])
        self.assertEqual(self.detect({"Package.swift": "platforms: [.macOS(.v13)]"}, "d"), [])

    def test_web(self):
        self.assertEqual(self.detect({"package.json": json.dumps({"dependencies": {"react": "1"}})}), ["web"])
        self.assertEqual(self.detect({"web/package.json": json.dumps({"devDependencies": {"vite": "1"}})}, "b"), ["web"])
        self.assertEqual(self.detect({"package.json": json.dumps({"dependencies": {"lodash": "1"}})}, "c"), [])

    def test_cli_and_library(self):
        self.assertEqual(self.detect({"pyproject.toml": "[project]\nname='x'\n[project.scripts]\nx = 'x:main'\n"}), ["cli"])
        self.assertEqual(self.detect({"pyproject.toml": "[project]\nname='x'\n"}, "b"), ["library"])
        self.assertEqual(self.detect({"setup.py": "setup(entry_points={})"}, "c"), ["cli"])
        self.assertEqual(self.detect({"setup.py": "setup()"}, "d"), ["library"])
        self.assertEqual(self.detect({"go.mod": "module x", "main.go": "package main\n"}, "e"), ["cli"])
        self.assertEqual(self.detect({"go.mod": "module x", "x.go": "package x\n"}, "f"), ["library"])
        self.assertEqual(self.detect({"Cargo.toml": "[package]\n[[bin]]\nname='x'\n"}, "g"), ["cli"])
        self.assertEqual(self.detect({"Cargo.toml": "[package]\n", "src/main.rs": ""}, "h"), ["cli"])
        self.assertEqual(self.detect({"Cargo.toml": "[package]\n", "src/lib.rs": ""}, "i"), ["library"])

    def test_multiple_depth_and_skips(self):
        got = self.detect({"android/AndroidManifest.xml": "", "ios/App.xcodeproj/x": "", "web/package.json": '{"dependencies":{"next":"1"}}'})
        self.assertEqual(got, ["android", "ios", "web"])
        self.assertEqual(self.detect({"node_modules/x/package.json": '{"dependencies":{"react":"1"}}',
                                      "build/AndroidManifest.xml": "", "a/b/c/d/AndroidManifest.xml": ""}, "deep"), [])

    def test_manual_override_sticks(self):
        proj = self.make_project("man")
        self.assertEqual(self.ok("platforms", "--project", "man", "--set", "web,cli")["platforms"], ["web", "cli"])
        (proj / "AndroidManifest.xml").write_text("")
        r = self.ok("platforms", "--project", "man")
        self.assertEqual((r["platforms"], r["manual"]), (["web", "cli"], True))
        self.assertEqual(self.run_han("platforms", "--project", "man", "--set", "amiga")[0], 1)
        entry = next(p for p in self.ok("list") if p["name"] == "man")
        self.assertTrue(entry["platforms_manual"])

    def test_new_detects_once_and_ignores_runs(self):
        self.use_fake_method()
        proj = Path(self.ok("new", "--name", "nw", "--root", "personal")["path"])
        entry = next(p for p in self.ok("list") if p["name"] == "nw")
        self.assertEqual((entry["platforms"], entry["platforms_manual"], entry["module_prefs"]), ([], False, {}))
        self.assertIn("han/runs/", (proj / ".gitignore").read_text().splitlines())

    def test_parallel_devices_config(self):
        self.ok("init")
        self.assertIs(self.ok("config", "get", "parallel_devices"), False)
        self.ok("config", "set", "parallel_devices", "true")
        self.assertIs(self.ok("config", "get", "parallel_devices"), True)
        self.assertEqual(self.run_han("config", "set", "parallel_devices", "maybe")[0], 1)


class Selection(ModuleBase):
    def test_selected_and_reasons(self):
        self.android_project()
        self.add_module("good")
        self.add_module("other-slot", [self.slot("build.compile")])
        self.add_module("ios-only", [self.slot(platforms=["ios"])])
        self.add_module("work-only", [self.slot(kinds=["work"])])
        self.add_module("root-limited", [self.slot(roots=["nowhere"])])
        self.add_module("os-limited", [self.slot(os=[o for o in han.OSES if o != han.current_os()])])
        self.add_module("needs-tool", [self.slot(requires=[{"bin": "han-no-such-tool-xyz", "hint": "Install it"}])])
        self.add_module("reserved", [self.slot("build.precheck")])
        sel = self.select()
        good = next(e for e in sel["entries"] if e["module"] == "good")
        self.assertEqual((good["selected"], good["platforms"], good["reasons"]), (True, ["android"], []))
        self.assertEqual(sel["by_platform"]["android"], {"status": "selected", "module": "good", "entry": 0,
                                                         "candidates": ["good", "needs-tool"], "unavailable": []})
        self.assertEqual(self.reasons(sel, "other-slot"), ["slot mismatch"])
        self.assertEqual(self.reasons(sel, "ios-only"), ["no common platform"])
        self.assertEqual(self.reasons(sel, "work-only"), ["kind not allowed"])
        self.assertEqual(self.reasons(sel, "root-limited"), ["root not allowed"])
        self.assertEqual(self.reasons(sel, "os-limited"), ["os not supported"])
        self.assertEqual(self.reasons(sel, "needs-tool"), ["missing requirement: han-no-such-tool-xyz (Install it)"])
        self.assertEqual(self.reasons(sel, "reserved"), ["slot mismatch"])
        pre = self.select("build.precheck")
        self.assertEqual(self.reasons(pre, "reserved"), ["contract not supported yet"])
        self.assertEqual(pre["by_platform"]["android"]["status"], "none")

    def test_unavailable_when_only_candidate_misses_requirement(self):
        self.android_project()
        self.add_module("needs-tool", [self.slot(requires=[{"bin": "han-no-such-tool-xyz"}])])
        self.assertEqual(self.select()["by_platform"]["android"]["status"], "unavailable")

    def test_unavailable_module_does_not_block_available_one(self):
        self.android_project()
        self.add_module("needs-tool", [self.slot(requires=[{"bin": "han-no-such-tool-xyz"}])])
        self.add_module("fine")
        self.assertEqual(self.select()["by_platform"]["android"]["module"], "fine")

    def test_ambiguity_and_prefer(self):
        self.android_project()
        self.add_module("mod-a")
        self.add_module("mod-b")
        sel = self.select()
        self.assertEqual(sel["by_platform"]["android"]["status"], "ambiguous")
        self.assertEqual(sorted(sel["by_platform"]["android"]["candidates"]), ["mod-a", "mod-b"])
        self.assertTrue(any("ambiguous for android" in r for r in self.reasons(sel, "mod-a")))
        self.assertFalse(any(e["selected"] for e in sel["entries"]))
        self.ok("module", "prefer", "--project", "app", "--slot", "build.verify", "--name", "mod-b")
        sel = self.select()
        self.assertEqual(sel["by_platform"]["android"]["module"], "mod-b")
        self.assertTrue(any("not preferred" in r for r in self.reasons(sel, "mod-a")))
        entry = next(p for p in self.ok("list") if p["name"] == "app")
        self.assertEqual(entry["module_prefs"], {"build.verify": ["mod-b"]})
        self.ok("module", "prefer", "--project", "app", "--slot", "build.verify", "--name", "mod-a")
        self.assertEqual(self.select()["by_platform"]["android"]["module"], "mod-a")

    def test_prefer_validation_and_per_platform(self):
        self.android_project()
        self.ok("platforms", "--project", "app", "--set", "android,ios")
        self.add_module("mod-a", [self.slot(platforms=["android", "ios"])])
        self.add_module("mod-b", [self.slot(platforms=["android"])])
        by = self.select()["by_platform"]
        self.assertEqual((by["android"]["status"], by["ios"]["module"]), ("ambiguous", "mod-a"))
        self.assertEqual(self.run_han("module", "prefer", "--project", "app", "--slot", "build.verify", "--name", "ghost")[0], 1)
        self.assertEqual(self.run_han("module", "prefer", "--project", "app", "--slot", "build.compile", "--name", "mod-a")[0], 1)
        self.assertEqual(self.run_han("module", "select", "--project", "app", "--slot", "build.nope")[0], 1)
        self.assertEqual(self.run_han("module", "select", "--project", "app")[0], 2)


class Run(ModuleBase):
    def run_module(self, slot, *extra, platform="android", project="app"):
        code, o, e = self.run_han("module", "run", "--project", project, "--slot", slot, "--platform", platform, *extra)
        return code, (json.loads(o) if o.strip() else None), e

    def test_compile_then_verify_happy_path(self):
        proj = self.android_project()
        self.add_module("fake-compile", [self.slot("build.compile")])
        self.add_module("fake-verify")
        code, res, _ = self.run_module("build.compile")
        self.assertEqual((code, res["status"], res["module"], res["exit_code"]), (0, "ok", "fake-compile", 0))
        run_dir = Path(res["run_dir"])
        self.assertEqual(run_dir.parent.parent, proj / "han" / "runs")
        self.assertEqual(run_dir.name, "build.compile-android")
        inp = json.loads((run_dir / "input.json").read_text())
        self.assertEqual(inp, {"contract": "compile-input/v1", "project": str(proj), "platform": "android",
                               "out_dir": str(run_dir), "variant": None})
        self.assertEqual(json.loads(Path(res["report"]).read_text())["status"], "ok")

        code, res2, _ = self.run_module("build.verify", "--launch-activity", ".Main")
        self.assertEqual((code, res2["status"], res2["run"]), (0, "pass", res["run"]))
        inp = json.loads((Path(res2["run_dir"]) / "input.json").read_text())
        self.assertEqual(inp["contract"], "verify-input/v1")
        self.assertEqual(inp["artifacts"], [{"type": "apk", "path": str(run_dir / "app.apk"), "app_id": "com.example.app"}])
        self.assertEqual(inp["launch"], {"activity": ".Main", "deeplink": None})
        self.assertEqual(inp["settle_s"], 5)
        lines = [json.loads(x) for x in (proj / "han" / "runs" / "index.jsonl").read_text().splitlines()]
        self.assertEqual([(x["slot"], x["status"], x["module"]) for x in lines],
                         [("build.compile", "ok", "fake-compile"), ("build.verify", "pass", "fake-verify")])
        self.assertIn("time", lines[0])

    def test_artifact_from_flag(self):
        self.android_project()
        self.add_module()
        apk = self.tmp / "my.apk"
        apk.write_text("x")
        code, res, _ = self.run_module("build.verify", "--artifact", f"apk:{apk}:com.my.app", "--launch-deeplink", "app://x")
        self.assertEqual(code, 0)
        inp = json.loads((Path(res["run_dir"]) / "input.json").read_text())
        self.assertEqual(inp["artifacts"], [{"type": "apk", "path": str(apk), "app_id": "com.my.app"}])
        self.assertEqual(inp["launch"]["deeplink"], "app://x")
        code, res, _ = self.run_module("build.verify", "--artifact", f"apk:{apk}")
        self.assertIsNone(json.loads((Path(res["run_dir"]) / "input.json").read_text())["artifacts"][0]["app_id"])
        code, res, _ = self.run_module("build.verify", "--artifact", "url:https://example.test/a")
        self.assertEqual(json.loads((Path(res["run_dir"]) / "input.json").read_text())["artifacts"],
                         [{"type": "url", "path": "https://example.test/a", "app_id": None}])
        self.assertEqual(self.run_module("build.verify", "--artifact", "apk:/no/such.apk")[0], 1)
        self.assertEqual(self.run_module("build.verify", "--artifact", "zip:/x")[0], 1)

    def test_verify_without_artifact_or_compile_report(self):
        self.android_project()
        self.add_module()
        code, _, err = self.run_module("build.verify")
        self.assertEqual(code, 1)
        self.assertIn("no compile report", err)

    def test_report_statuses_and_exit_codes(self):
        self.android_project()
        apk = self.tmp / "a.apk"
        apk.write_text("x")
        for mode, status, code in (("ok", "pass", 0), ("exit1", "pass", 0), ("fail", "fail", 1), ("blocked", "blocked", 3)):
            self.ok("module", "remove", "--name", "fake-verify") if mode != "ok" else None
            self.add_module(slots=[self.slot(mode=mode)])
            c, res, _ = self.run_module("build.verify", "--artifact", f"apk:{apk}")
            self.assertEqual((c, res["status"]), (code, status), mode)

    def test_invalid_reports_fail(self):
        self.android_project()
        apk = self.tmp / "a.apk"
        apk.write_text("x")
        for mode in ("invalid", "nowrite", "wrongplatform", "outside"):
            self.add_module(slots=[self.slot(mode=mode)])
            c, res, _ = self.run_module("build.verify", "--artifact", f"apk:{apk}")
            self.assertEqual((c, res["status"], res["reason"]), (1, "fail", "invalid report"), mode)
            self.assertIn("invalid report", res["summary"])

    def test_timeout_is_blocked(self):
        self.android_project()
        self.add_module(slots=[self.slot(mode="sleep", timeout_s=1)])
        apk = self.tmp / "a.apk"
        apk.write_text("x")
        c, res, _ = self.run_module("build.verify", "--artifact", f"apk:{apk}")
        self.assertEqual((c, res["status"], res["reason"], res["report"]), (3, "blocked", "timeout", None))
        self.assertIsNone(res["exit_code"])

    def test_unstartable_module_is_blocked(self):
        self.android_project()
        slot = self.slot()
        slot["entry"]["argv"] = ["han-no-such-binary-xyz", "x"]
        self.add_module(slots=[slot])
        apk = self.tmp / "a.apk"
        apk.write_text("x")
        c, res, _ = self.run_module("build.verify", "--artifact", f"apk:{apk}")
        self.assertEqual((c, res["status"]), (3, "blocked"))

    def test_no_shell_arguments_stay_literal(self):
        proj = self.android_project()
        slot = self.slot()
        slot["entry"]["argv"] = [PY, "-c", "import sys; open(sys.argv[1], 'w')", "$(touch marker)"]
        self.add_module(slots=[slot])
        apk = self.tmp / "a.apk"
        apk.write_text("x")
        self.run_module("build.verify", "--artifact", f"apk:{apk}")
        self.assertTrue((proj / "$(touch marker)").is_file())
        self.assertFalse((proj / "marker").exists())

    def test_placeholders_substituted_in_one_pass(self):
        argv = han.substitute(["${MODULE_ROOT}/x", "{input}", "{output}", "a{input}b"],
                              {"${MODULE_ROOT}": "/m/{output}", "{input}": "/i/{input}{output}", "{output}": "/o/${MODULE_ROOT}"})
        self.assertEqual(argv, ["/m/{output}/x", "/i/{input}{output}", "/o/${MODULE_ROOT}", "a/i/{input}{output}b"])

    def test_module_root_with_braces_is_used_literally(self):
        self.android_project()
        d = self.make_module("braces")
        odd = self.tmp / "mods" / "odd{output}dir"
        shutil.move(str(d), str(odd))
        self.ok("module", "add", "--path", str(odd))
        apk = self.tmp / "a.apk"
        apk.write_text("x")
        c, res, _ = self.run_module("build.verify", "--artifact", f"apk:{apk}")
        self.assertEqual((c, res["status"]), (0, "pass"))

    def test_refusals(self):
        self.android_project()
        self.assertEqual(self.run_module("build.verify")[0], 1)
        self.add_module("mod-a")
        self.add_module("mod-b")
        code, _, err = self.run_module("build.verify")
        self.assertEqual(code, 1)
        self.assertIn("ambiguous", err)
        self.ok("module", "remove", "--name", "mod-a")
        self.ok("module", "remove", "--name", "mod-b")
        self.add_module("needs-tool", [self.slot(requires=[{"bin": "han-no-such-tool-xyz"}])])
        self.assertEqual(self.run_module("build.verify")[0], 3)
        self.assertEqual(self.run_module("build.verify", platform="ios")[0], 1)
        self.assertEqual(self.run_module("build.verify", platform="amiga")[0], 1)
        self.assertEqual(self.run_module("build.precheck")[0], 1)
        self.assertEqual(self.run_han("module", "run", "--project", "app", "--slot", "build.verify")[0], 2)
        self.assertEqual(self.run_han("module", "run", "--project", "app", "--slot", "build.verify", "--platform", "android",
                                      "--launch-activity", "a", "--launch-deeplink", "b")[0], 2)


class ReviewFixes(ModuleBase):
    def run_module(self, slot, *extra, platform="android", project="app"):
        code, o, e = self.run_han("module", "run", "--project", project, "--slot", slot, "--platform", platform, *extra)
        return code, (json.loads(o) if o.strip() else None), e

    def apk(self):
        apk = self.tmp / "a.apk"
        apk.write_text("x")
        return apk

    def validate(self, name, obj):
        return han.validate_contract(name, obj)

    # B1
    def test_duplicate_slot_platform_pair_is_invalid(self):
        self.ok("init")
        d = self.make_module(slots=[self.slot(platforms=["android", "ios"]), self.slot(platforms=["ios", "web"])])
        code, _, err = self.run_han("module", "add", "--path", str(d))
        self.assertEqual(code, 1)
        self.assertIn("slot build.verify platform ios is already declared by slots[0]", err)
        d = self.make_module("ok-split", slots=[self.slot(platforms=["android"]), self.slot(platforms=["ios"]),
                                                self.slot("build.compile", platforms=["android"])])
        self.ok("module", "add", "--path", str(d))

    def test_run_uses_the_entry_selection_chose(self):
        self.android_project()
        self.add_module(slots=[self.slot(platforms=["ios"], mode="fail"), self.slot(platforms=["android"], mode="ok")])
        sel = self.select()
        self.assertEqual((sel["by_platform"]["android"]["module"], sel["by_platform"]["android"]["entry"]), ("fake-verify", 1))
        self.assertEqual([(e["index"], e["selected"]) for e in sel["entries"]], [(0, False), (1, True)])
        code, res, _ = self.run_module("build.verify", "--artifact", f"apk:{self.apk()}")
        self.assertEqual((code, res["status"]), (0, "pass"))

    # B2
    def test_verify_report_pass_must_be_consistent(self):
        ok = {**VERIFY_REPORT}
        self.assertEqual(self.validate("verify-report/v1", ok), [])
        crash = [{"type": "crash", "process": "p", "summary": "s"}]
        cases = [({**ok, "crashes": crash}, "crashes"),
                 ({**ok, "steps": [{"name": "launch", "status": "fail"}]}, "failed or blocked"),
                 ({**ok, "steps": [{"name": "boot", "status": "blocked"}]}, "failed or blocked"),
                 ({**ok, "steps": []}, "at least one step")]
        for rep, want in cases:
            errs = self.validate("verify-report/v1", rep)
            self.assertTrue(any(want in e for e in errs), (want, errs))
        # non-pass reports may carry crashes, failed steps or no steps
        self.assertEqual(self.validate("verify-report/v1", {**ok, "status": "fail", "crashes": crash,
                                                             "steps": [{"name": "launch", "status": "fail"}]}), [])
        self.assertEqual(self.validate("verify-report/v1", {**ok, "status": "blocked", "steps": []}), [])

    def test_compile_report_ok_needs_artifacts(self):
        errs = self.validate("compile-report/v1", {**COMPILE_REPORT, "artifacts": []})
        self.assertTrue(any("at least one artifact" in e for e in errs), errs)
        self.assertEqual(self.validate("compile-report/v1", {**COMPILE_REPORT, "status": "skipped", "artifacts": []}), [])
        self.assertEqual(self.validate("compile-report/v1", {**COMPILE_REPORT, "status": "fail", "artifacts": []}), [])

    # B3
    def make_compile_report(self, proj, run, platform="android", status="ok", with_art=True):
        d = proj / "han" / "runs" / run / f"build.compile-{platform}"
        d.mkdir(parents=True)
        arts = [{"type": "apk", "path": f"/abs/{run}.apk", "app_id": None}] if with_art else []
        (d / "output.json").write_text(json.dumps({"contract": "compile-report/v1", "status": status, "platform": platform,
                                                   "artifacts": arts, "log": None, "summary": "s"}))

    def verify_input(self, res):
        return json.loads((Path(res["run_dir"]) / "input.json").read_text())

    def test_artifact_lookup_with_run_uses_only_that_run(self):
        proj = self.android_project()
        self.add_module()
        self.make_compile_report(proj, "20260101-000001")
        self.make_compile_report(proj, "20260101-000002")
        code, res, _ = self.run_module("build.verify", "--run", "20260101-000001")
        self.assertEqual((code, res["run"]), (0, "20260101-000001"))
        self.assertEqual(self.verify_input(res)["artifacts"][0]["path"], "/abs/20260101-000001.apk")
        (proj / "han" / "runs" / "manual").mkdir()
        code, _, err = self.run_module("build.verify", "--run", "manual")
        self.assertEqual(code, 1)
        self.assertIn("no compile report for android in run manual", err)
        code, _, err = self.run_module("build.verify", "--run", "20260101-000003")
        self.assertEqual(code, 1)

    def test_artifact_lookup_without_run_takes_newest_timestamp_run_with_a_report(self):
        proj = self.android_project()
        self.add_module()
        self.make_compile_report(proj, "20260101-000001")
        self.make_compile_report(proj, "zzz-not-a-stamp")
        (proj / "han" / "runs" / "20260102-000000").mkdir()  # newer folder, no compile report
        self.make_compile_report(proj, "20260101-000009", platform="ios")
        code, res, _ = self.run_module("build.verify")
        self.assertEqual((code, res["run"]), (0, "20260101-000001"))
        self.assertEqual(self.verify_input(res)["artifacts"][0]["path"], "/abs/20260101-000001.apk")
        self.assertTrue(Path(res["run_dir"]).parent.name == "20260101-000001")

    def test_artifact_lookup_newest_report_must_have_artifacts(self):
        proj = self.android_project()
        self.add_module()
        self.make_compile_report(proj, "20260101-000001")
        self.make_compile_report(proj, "20260101-000002", status="fail", with_art=False)
        code, _, err = self.run_module("build.verify")
        self.assertEqual(code, 1)
        self.assertIn("has no artifacts", err)

    # S1
    def test_entry_argv0_rules(self):
        def check(a0):
            return han.check_argv0(a0)
        for good in ("python3", "adb", "node.js", "${MODULE_ROOT}/bin/run", "${MODULE_ROOT}/a.py"):
            self.assertIsNone(check(good), good)
        for bad in ("/usr/bin/python3", "./run", "bin/run", "../x", "${MODULE_ROOT}/../x", "${MODULE_ROOT}/", "{input}",
                    "${HOME}/x", "a b", ""):
            self.assertIsNotNone(check(bad), bad)
        self.ok("init")
        d = self.make_module()
        m = json.loads((d / "han-module.json").read_text())
        m["slots"][0]["entry"]["argv"][0] = "/usr/bin/python3"
        (d / "han-module.json").write_text(json.dumps(m))
        code, _, err = self.run_han("module", "add", "--path", str(d))
        self.assertEqual(code, 1)
        self.assertIn("entry.argv[0]", err)

    # S2
    def test_stale_module_is_flagged_and_refused(self):
        self.android_project()
        d = self.add_module()
        self.assertFalse(self.ok("module", "list")[0]["stale"])
        self.assertFalse(self.ok("module", "check", "--name", "fake-verify")["stale"])
        m = json.loads((d / "han-module.json").read_text())
        m["slots"][0]["timeout_s"] = 61
        (d / "han-module.json").write_text(json.dumps(m))
        row = self.ok("module", "list")[0]
        self.assertTrue(row["stale"])
        self.assertFalse(row["slots"][0]["available"])
        self.assertIn("module add", row["slots"][0]["missing"][0])
        code, o, _ = self.run_han("module", "check", "--name", "fake-verify")
        self.assertEqual((code, json.loads(o)["stale"]), (1, True))
        code, res, err = self.run_module("build.verify", "--artifact", f"apk:{self.apk()}")
        self.assertEqual(code, 3)
        self.assertEqual(res["status"], "refused")
        self.assertIn("module add", err)
        self.assertEqual(self.select()["by_platform"]["android"]["status"], "unavailable")
        self.ok("module", "add", "--path", str(d))
        self.assertEqual(self.run_module("build.verify", "--artifact", f"apk:{self.apk()}")[0], 0)

    def test_missing_module_root_is_stale(self):
        self.android_project()
        d = self.add_module()
        shutil.rmtree(d)
        row = self.ok("module", "list")[0]
        self.assertTrue(row["stale"])
        self.assertIn("missing", row["stale_reason"])
        code, res, err = self.run_module("build.verify", "--artifact", f"apk:{self.apk()}")
        self.assertEqual((code, res["status"]), (3, "refused"))
        self.assertIn("module add", err)

    # S3
    def test_refusals_also_print_json(self):
        self.android_project()
        code, res, _ = self.run_module("build.verify")
        self.assertEqual((code, res["status"], res["platform"]), (1, "refused", "android"))
        self.assertIn("no module selected", res["reason"])
        self.add_module("mod-a")
        self.add_module("mod-b")
        code, res, _ = self.run_module("build.verify")
        self.assertEqual((code, res["status"], sorted(res["candidates"])), (1, "refused", ["mod-a", "mod-b"]))
        self.add_module("needs-tool", [self.slot("build.compile", requires=[{"bin": "han-no-such-tool-xyz", "hint": "Install it"}])])
        code, res, err = self.run_module("build.compile")
        self.assertEqual((code, res["status"]), (3, "refused"))
        self.assertIn("Install it", res["reason"])
        self.assertEqual(res["unavailable"][0]["module"], "needs-tool")
        code, res, _ = self.run_module("build.verify")  # still ambiguous; compile refusal did not change anything
        self.assertEqual(code, 1)

    # S4
    @staticmethod
    def alive(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        stat = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        return bool(stat) and not stat.startswith("Z")

    def wait_dead(self, pid, seconds=10):
        end = time.time() + seconds
        while time.time() < end:
            if not self.alive(pid):
                return True
            time.sleep(0.1)
        return False

    def test_timeout_kills_the_whole_process_group(self):
        self.android_project()
        for mode in ("grandchild", "grandchild-ignore"):
            self.add_module(slots=[self.slot(mode=mode, timeout_s=1)])
            with mock.patch.object(han, "KILL_GRACE_S", 0.3):
                code, res, _ = self.run_module("build.verify", "--artifact", f"apk:{self.apk()}")
            self.assertEqual((code, res["reason"]), (3, "timeout"), mode)
            pid = int((Path(res["run_dir"]) / "gc.pid").read_text())
            self.assertTrue(self.wait_dead(pid), f"grandchild survived ({mode})")

    def test_sigterm_to_han_kills_the_module_group(self):
        proj = self.android_project()
        self.add_module(slots=[self.slot(mode="grandchild", timeout_s=120)])
        proc = subprocess.Popen([sys.executable, han.__file__, "module", "run", "--project", "app", "--slot", "build.verify",
                                 "--platform", "android", "--artifact", f"apk:{self.apk()}"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(proc.kill)
        pid_file = None
        end = time.time() + 15
        while time.time() < end and pid_file is None:
            found = list((proj / "han" / "runs").glob("*/build.verify-android/gc.pid"))
            pid_file = found[0] if found and found[0].read_text().strip() else None
            time.sleep(0.1)
        self.assertIsNotNone(pid_file, "module did not start")
        pid = int(pid_file.read_text())
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=15), 128 + signal.SIGTERM)
        self.assertTrue(self.wait_dead(pid), "grandchild survived SIGTERM to han")

    # S6
    def test_preferred_but_unavailable_module_is_not_silently_replaced(self):
        self.android_project()
        self.add_module("mod-a", [self.slot(requires=[{"bin": "han-no-such-tool-xyz", "hint": "Install it"}])])
        self.add_module("mod-b")
        self.assertEqual(self.select()["by_platform"]["android"]["module"], "mod-b")  # unavailable ones do not make it ambiguous
        self.ok("module", "prefer", "--project", "app", "--slot", "build.verify", "--name", "mod-a")
        by = self.select()["by_platform"]["android"]
        self.assertEqual((by["status"], by["module"]), ("unavailable", None))
        self.assertEqual(by["unavailable"], [{"module": "mod-a", "reasons": ["missing requirement: han-no-such-tool-xyz (Install it)"]}])
        code, res, _ = self.run_module("build.verify", "--artifact", f"apk:{self.apk()}")
        self.assertEqual(code, 3)
        self.assertIn("Install it", res["reason"])

    # NITs
    def test_registry_entries_are_validated(self):
        self.ok("init")
        (self.home / "modules.json").write_text(json.dumps([{"name": "x"}]))
        for argv in (("module", "list"), ("module", "check", "--name", "x")):
            code, _, err = self.run_han(*argv)
            self.assertEqual(code, 2, argv)
            self.assertIn("modules.json entry x is invalid", err)
            self.assertNotIn("Traceback", err)
        (self.home / "modules.json").write_text(json.dumps(["nope"]))
        code, _, err = self.run_han("module", "list")
        self.assertEqual(code, 2)
        # recovery: remove and add still work on a broken registry
        (self.home / "modules.json").write_text(json.dumps([{"name": "x"}]))
        self.ok("module", "remove", "--name", "x")
        self.assertEqual(self.ok("module", "list"), [])

    def test_unknown_manifest_keys_are_rejected(self):
        self.ok("init")
        for mutate, want in ((lambda m: m.update(extra=1), "unknown key 'extra'"),
                             (lambda m: m["slots"][0].update(platform=["android"]), "unknown key 'platform'"),
                             (lambda m: m["slots"][0]["entry"].update(shell=True), "unknown key 'shell'"),
                             (lambda m: m["slots"][0].update(requires=[{"bin": "adb", "sdk_dir": "x"}]), "unknown key 'sdk_dir'")):
            d = self.make_module()
            m = json.loads((d / "han-module.json").read_text())
            mutate(m)
            (d / "han-module.json").write_text(json.dumps(m))
            code, _, err = self.run_han("module", "add", "--path", str(d))
            self.assertEqual(code, 1)
            self.assertIn(want, err)

    def test_detection_skips_more_folders_and_is_precise(self):
        proj = self.make_project("det2")
        for sub in (".venv", "venv", "target", "dist", "DerivedData", ".dart_tool", "vendor"):
            (proj / sub).mkdir()
            (proj / sub / "AndroidManifest.xml").write_text("")
        self.assertEqual(self.ok("platforms", "--project", "det2")["platforms"], [])
        (proj / "Package.swift").write_text('// supports iOS apps\nplatforms: [.macOS(.v13)]')
        self.assertEqual(self.ok("platforms", "--project", "det2")["platforms"], [])
        (proj / "Package.swift").write_text("platforms: [.iOS(.v16)]")
        self.assertEqual(self.ok("platforms", "--project", "det2")["platforms"], ["ios"])

    def test_go_main_is_only_scanned_with_go_mod(self):
        proj = self.make_project("gom")
        (proj / "main.go").write_text("package main\n")
        with mock.patch.object(han, "read_text_safe", wraps=han.read_text_safe) as spy:
            self.assertEqual(self.ok("platforms", "--project", "gom")["platforms"], [])
        self.assertFalse(any(str(c.args[0]).endswith("main.go") for c in spy.call_args_list))


class Policy(Base):
    def test_policy_output(self):
        self.make_project("w", kind="work")
        self.make_project("p", kind="personal")
        self.ok("config", "set", "policies.work.git_email", "me@corp.example")
        w = self.ok("policy", "--project", "w")
        self.assertEqual(w, {"project": "w", "kind": "work", "public_remote_allowed": False, "ai_attribution": False,
                             "git_email": "me@corp.example"})
        self.assertIs(self.ok("policy", "--project", "p")["public_remote_allowed"], True)
        self.assertEqual(self.run_han("policy", "--project", "nope")[0], 1)


if __name__ == "__main__":
    unittest.main()
