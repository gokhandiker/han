import contextlib
import io
import json
import os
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


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.roots = self.tmp / "roots"
        self.roots.mkdir()
        env = mock.patch.dict(os.environ, {"HAN_HOME": str(self.home), "HAN_TODAY": "2026-01-02"})
        env.start()
        self.addCleanup(env.stop)
        for name, val in (("TEMPLATES_DIR", FIX / "templates"), ("DEFAULTS_DIR", FIX / "defaults")):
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

    def make_project(self, name="demo", lane="full", lang="en", phase="idea", docs=("brief", "spec", "plan", "tasks"), kind="personal"):
        if not (self.home / "projects.json").exists():
            self.init_with_roots()
        proj = self.tmp / "projs" / name
        (proj / "han").mkdir(parents=True)
        for d in docs:
            shutil.copyfile(FIX / "docs" / lang / f"{d}.md", proj / "han" / f"{d}.md")
        projects = json.loads((self.home / "projects.json").read_text())
        projects.append({"name": name, "path": str(proj), "root": kind, "kind": kind, "lane": lane, "phase": phase,
                         "language": lang, "created": "2026-01-01", "updated": "2026-01-01"})
        (self.home / "projects.json").write_text(json.dumps(projects))
        return proj

    def edit(self, proj, fname, old, new):
        p = proj / "han" / fname
        text = p.read_text()
        self.assertIn(old, text)
        p.write_text(text.replace(old, new))

    def phase_of(self, name):
        return next(p["phase"] for p in self.ok("list") if p["name"] == name)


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
    def test_full_lane_en(self):
        self.init_with_roots()
        r = self.ok("new", "--name", "my-tool", "--root", "personal")
        proj = Path(r["path"])
        self.assertEqual(proj, self.roots / "p" / "my-tool")
        self.assertEqual(r["docs_dir"], str(proj / "han"))
        for f in ("brief.md", "spec.md", "plan.md", "tasks.md", "decisions.md"):
            self.assertTrue((proj / "han" / f).is_file(), f)
        self.assertTrue((proj / "CLAUDE.md").is_file() and (proj / "README.md").is_file())
        brief = (proj / "han" / "brief.md").read_text()
        self.assertIn("# my-tool", brief)
        self.assertIn("Date: 2026-01-02", brief)
        self.assertIn("Kind: personal", brief)
        self.assertNotIn("{{", brief)
        self.assertTrue((proj / ".git").exists())
        head = subprocess.run(["git", "-C", str(proj), "symbolic-ref", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(head, "refs/heads/main")
        self.assertEqual((r["phase"], r["lane"], r["language"]), ("idea", "full", "en"))
        self.assertEqual(self.ok("list")[0]["next"], "/han:idea")

    def test_fast_lane_tr(self):
        self.init_with_roots()
        r = self.ok("new", "--name", "hizli", "--root", "work", "--lane", "fast", "--language", "tr")
        proj = Path(r["path"])
        self.assertFalse((proj / "han" / "spec.md").exists())
        self.assertFalse((proj / "han" / "plan.md").exists())
        self.assertIn("## Sorun", (proj / "han" / "brief.md").read_text())
        self.assertIn("(tr, work)", (proj / "CLAUDE.md").read_text())
        self.assertEqual((r["kind"], r["lane"], r["language"]), ("work", "fast", "tr"))

    def test_language_defaults_from_config(self):
        self.init_with_roots()
        self.ok("config", "set", "language", "tr")
        self.assertEqual(self.ok("new", "--name", "a", "--root", "personal")["language"], "tr")

    def test_git_email_policy(self):
        self.init_with_roots()
        self.ok("config", "set", "policies.work.git_email", "me@corp.example")
        w = Path(self.ok("new", "--name", "w1", "--root", "work")["path"])
        p = Path(self.ok("new", "--name", "p1", "--root", "personal")["path"])
        get = lambda d: subprocess.run(["git", "-C", str(d), "config", "--local", "user.email"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(get(w), "me@corp.example")
        self.assertEqual(get(p), "")

    def test_name_collision(self):
        self.init_with_roots()
        self.ok("new", "--name", "dup", "--root", "personal")
        code, _, err = self.run_han("new", "--name", "dup", "--root", "work")
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)

    def test_non_empty_folder_refused(self):
        self.init_with_roots()
        busy = self.roots / "p" / "busy"
        busy.mkdir(parents=True)
        (busy / "file.txt").write_text("x")
        self.assertEqual(self.run_han("new", "--name", "busy", "--root", "personal")[0], 1)
        self.assertEqual((busy / "file.txt").read_text(), "x")
        self.assertEqual(self.ok("list"), [])

    def test_empty_existing_folder_allowed(self):
        self.init_with_roots()
        (self.roots / "p" / "empty").mkdir(parents=True)
        self.ok("new", "--name", "empty", "--root", "personal")

    def test_path_escape_refused(self):
        self.init_with_roots()
        outside = self.tmp / "outside"
        outside.mkdir()
        (self.roots / "p").mkdir()
        os.symlink(outside, self.roots / "p" / "sneaky")
        self.assertEqual(self.run_han("new", "--name", "sneaky", "--root", "personal")[0], 1)
        self.assertEqual(list(outside.iterdir()), [])
        for bad in ("../evil", "a/b", "Bad", "-x", ""):
            self.assertEqual(self.run_han("new", f"--name={bad}", "--root", "personal")[0], 1, bad)

    def test_unknown_root_and_bad_options(self):
        self.init_with_roots()
        self.assertEqual(self.run_han("new", "--name", "a", "--root", "nope")[0], 1)
        self.assertEqual(self.run_han("new", "--name", "a", "--root", "personal", "--lane", "x")[0], 1)
        self.assertEqual(self.run_han("new", "--name", "a", "--root", "personal", "--language", "de")[0], 1)

    def test_missing_template_exits_2_and_creates_nothing(self):
        self.init_with_roots()
        with mock.patch.object(han, "TEMPLATES_DIR", self.tmp / "none"):
            self.assertEqual(self.run_han("new", "--name", "a", "--root", "personal")[0], 2)
        self.assertFalse((self.roots / "p" / "a").exists())


class ListWhereNext(Base):
    def test_next_per_phase(self):
        self.make_project("a", phase="idea")
        self.make_project("b", phase="brief-approved")
        self.make_project("c", lane="fast", phase="brief-approved")
        self.make_project("d", phase="spec-approved")
        self.make_project("e", phase="building")
        for n, ph in (("f", "done"), ("g", "parked"), ("h", "dropped")):
            self.make_project(n, phase=ph)
        nxt = {p["name"]: p["next"] for p in self.ok("list")}
        self.assertEqual(nxt, {"a": "/han:idea", "b": "/han:spec", "c": "/han:build", "d": "/han:build",
                               "e": "/han:build", "f": None, "g": None, "h": None})

    def test_where(self):
        proj = self.make_project("demo")
        (proj / "src" / "deep").mkdir(parents=True)
        self.assertEqual(self.ok("where", "--cwd", str(proj / "src" / "deep"))["name"], "demo")
        self.assertEqual(self.ok("where", "--cwd", str(proj))["next"], "/han:idea")
        self.assertIsNone(self.ok("where", "--cwd", str(self.tmp)))
        self.assertIsNone(self.ok("where", "--cwd", str(proj) + "-other"))


class Phase(Base):
    def test_forward_skip_refused(self):
        self.make_project()
        code, _, err = self.run_han("phase", "--project", "demo", "--set", "building")
        self.assertEqual(code, 1)
        self.assertIn("skip", err)
        self.assertEqual(self.phase_of("demo"), "idea")

    def test_full_progression_with_gates(self):
        self.make_project()
        self.ok("phase", "--project", "demo", "--set", "brief-approved")
        r = self.ok("phase", "--project", "demo", "--set", "spec-approved")
        self.assertEqual((r["phase"], r["updated"]), ("spec-approved", "2026-01-02"))
        proj = self.tmp / "projs" / "demo"
        self.ok("phase", "--project", "demo", "--set", "building")
        self.assertEqual(self.run_han("phase", "--project", "demo", "--set", "done")[0], 1)
        p = proj / "han" / "tasks.md"
        p.write_text(p.read_text().replace("- [ ]", "- [x]"))
        self.ok("phase", "--project", "demo", "--set", "done")

    def test_gate_blocks_when_check_fails(self):
        proj = self.make_project(phase="brief-approved")
        self.edit(proj, "spec.md", "- WHEN a user runs it THEN it greets", "no scenario")
        code, _, err = self.run_han("phase", "--project", "demo", "--set", "spec-approved")
        self.assertEqual(code, 1)
        self.assertIn("R1", err)
        self.assertEqual(self.phase_of("demo"), "brief-approved")

    def test_building_gate_blocks_on_question(self):
        proj = self.make_project(phase="spec-approved")
        self.edit(proj, "plan.md", "## Approach\nText.", "## Approach\n[QUESTION] which db?")
        self.assertEqual(self.run_han("phase", "--project", "demo", "--set", "building")[0], 1)

    def test_backward_and_side_phases_allowed(self):
        self.make_project(phase="building")
        self.ok("phase", "--project", "demo", "--set", "idea")
        self.ok("phase", "--project", "demo", "--set", "parked")
        self.ok("phase", "--project", "demo", "--set", "brief-approved")
        self.ok("phase", "--project", "demo", "--set", "dropped")
        self.ok("phase", "--project", "demo", "--set", "dropped")

    def test_resume_from_parked_cannot_skip(self):
        self.make_project(phase="parked")
        self.assertEqual(self.run_han("phase", "--project", "demo", "--set", "building")[0], 1)

    def test_fast_lane_skips_spec_phase(self):
        self.make_project("f", lane="fast", phase="brief-approved", docs=("brief", "tasks"))
        self.assertEqual(self.run_han("phase", "--project", "f", "--set", "spec-approved")[0], 1)
        self.ok("phase", "--project", "f", "--set", "building")

    def test_unknown_phase_and_project(self):
        self.make_project()
        self.assertEqual(self.run_han("phase", "--project", "demo", "--set", "weird")[0], 1)
        self.assertEqual(self.run_han("phase", "--project", "nope", "--set", "idea")[0], 1)


class Check(Base):
    def check(self, stage="build", name="demo"):
        code, o, _ = self.run_han("check", "--project", name, "--stage", stage)
        return code, json.loads(o)

    def test_all_pass_both_languages(self):
        for lang in ("en", "tr"):
            self.make_project(f"p-{lang}", lang=lang)
            for stage in ("brief", "spec", "build"):
                code, res = self.check(stage, f"p-{lang}")
                self.assertEqual((code, res["ok"], res["errors"]), (0, True, []), f"{lang} {stage}")
            self.assertEqual(self.check("build", f"p-{lang}")[1]["open_tasks"], 2)

    def test_language_comes_from_project_not_files(self):
        self.make_project("x", lang="en")
        shutil.copyfile(FIX / "docs" / "tr" / "brief.md", self.tmp / "projs" / "x" / "han" / "brief.md")
        code, res = self.check("brief", "x")
        self.assertEqual(code, 1)
        self.assertTrue(any("Problem" in e for e in res["errors"]))

    def test_brief_failures(self):
        proj = self.make_project()
        shutil.copyfile(FIX / "docs-failing" / "brief-missing-heading.md", proj / "han" / "brief.md")
        code, res = self.check("brief")
        self.assertEqual(code, 1)
        self.assertTrue(any("'## Users'" in e for e in res["errors"]))

    def test_brief_out_of_order_missing_status_and_decision(self):
        proj = self.make_project()
        text = (proj / "han" / "brief.md").read_text()
        text = text.replace("Status: approved\n", "").replace("Decision: go", "")
        text = text.replace("## Problem", "## TMP").replace("## Users", "## Problem").replace("## TMP", "## Users")
        (proj / "han" / "brief.md").write_text(text)
        errs = self.check("brief")[1]["errors"]
        self.assertTrue(any("out of order" in e for e in errs))
        self.assertTrue(any("Status" in e for e in errs))
        self.assertTrue(any("Decision" in e for e in errs))

    def test_brief_file_missing(self):
        self.make_project(docs=())
        self.assertEqual(self.check("brief")[0], 1)

    def test_spec_requires_approved_go_brief(self):
        proj = self.make_project()
        self.edit(proj, "brief.md", "Status: approved", "Status: draft")
        self.assertEqual(self.check("brief")[0], 0)
        self.assertEqual(self.check("spec")[0], 1)
        self.edit(proj, "brief.md", "Status: draft", "Status: approved")
        self.edit(proj, "brief.md", "Decision: go", "Decision: park")
        self.assertEqual(self.check("spec")[0], 1)

    def test_spec_missing_scenario(self):
        proj = self.make_project()
        shutil.copyfile(FIX / "docs-failing" / "spec-no-scenario.md", proj / "han" / "spec.md")
        res = self.check("spec")[1]
        self.assertTrue(any("R1" in e and "scenario" in e for e in res["errors"]))

    def test_scenario_without_then_does_not_count(self):
        proj = self.make_project(lang="tr")
        self.edit(proj, "spec.md", "THEN selam verir", "selam verir")
        self.assertTrue(any("R1" in e for e in self.check("spec")[1]["errors"]))

    def test_duplicate_requirement_id(self):
        proj = self.make_project()
        self.edit(proj, "spec.md", "### R2 Exit", "### R1 Exit")
        self.assertTrue(any("duplicate" in e for e in self.check("spec")[1]["errors"]))

    def test_task_unknown_requirement(self):
        proj = self.make_project()
        shutil.copyfile(FIX / "docs-failing" / "tasks-unknown-ref.md", proj / "han" / "tasks.md")
        res = self.check("spec")[1]
        self.assertTrue(any("unknown requirement R9" in e for e in res["errors"]))

    def test_uncovered_requirement_is_warning(self):
        proj = self.make_project()
        self.edit(proj, "tasks.md", "(R2)", "(R1)")
        self.edit(proj, "tasks.md", "(R1, R2)", "(R1)")
        code, res = self.check("spec")
        self.assertEqual(code, 0)
        self.assertEqual(res["errors"], [])
        self.assertTrue(any("R2" in w for w in res["warnings"]))

    def test_build_blocked_by_question_in_either_language(self):
        for lang in ("en", "tr"):
            proj = self.make_project(f"q-{lang}", lang=lang)
            p = proj / "han" / "spec.md"
            p.write_text(p.read_text() + "\n[QUESTION] open?\n")
            code, res = self.check("build", f"q-{lang}")
            self.assertEqual(code, 1)
            self.assertTrue(any("[QUESTION]" in e for e in res["errors"]))
            self.assertEqual(self.check("spec", f"q-{lang}")[0], 0)

    def test_build_requires_approved_spec_and_plan(self):
        proj = self.make_project()
        self.edit(proj, "plan.md", "Status: approved", "Status: draft")
        res = self.check("build")[1]
        self.assertEqual([e for e in res["errors"] if "plan.md" in e], ["plan.md: Status must be approved"])

    def test_fast_lane_build(self):
        proj = self.make_project("f", lane="fast", docs=("brief", "tasks"))
        code, res = self.check("build", "f")
        self.assertEqual((code, res["open_tasks"]), (0, 2))
        self.assertEqual(self.check("spec", "f")[0], 1)
        self.edit(proj, "brief.md", "Status: approved", "Status: draft")
        self.assertEqual(self.check("build", "f")[0], 1)
        self.edit(proj, "brief.md", "Status: draft", "Status: approved")
        (proj / "han" / "tasks.md").write_text("# t\nStatus: approved\n\n## Tasks\nnone\n")
        self.assertTrue(any("at least one task" in e for e in self.check("build", "f")[1]["errors"]))
        (proj / "han" / "tasks.md").unlink()
        self.assertEqual(self.check("build", "f")[0], 1)

    def test_invalid_project_name(self):
        self.make_project()
        self.assertEqual(self.run_han("check", "--project", "../x", "--stage", "brief")[0], 1)


class Plugins(Base):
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
        self.assertEqual(self.ctx(), "")

    def test_no_data_home_prints_nothing_exit_0(self):
        self.assertEqual(self.ctx(), "")

    def test_inside_project(self):
        proj = self.make_project(phase="brief-approved")
        out = self.ctx(proj)
        self.assertIn("demo", out)
        self.assertIn("personal", out)
        self.assertIn("full lane", out)
        self.assertIn("brief-approved", out)
        self.assertIn("/han:spec", out)

    def test_outside_with_plugins(self):
        self.init_with_roots()
        self.add_plugin("alpha")
        out = self.ctx()
        self.assertIn("- /alpha:run — build — use when u; avoid when a; kinds personal,work; cost low", out)
        self.assertNotIn("Han project", out)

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
        for i in range(40):
            self.add_plugin(f"plug{i:02d}", use_when="x" * 150, avoid_when="y" * 100)
        out = self.ctx()
        self.assertLessEqual(len(out), 2000)
        self.assertRegex(out, r"… \d+ more")

    def test_broken_config_exit_0(self):
        self.init_with_roots()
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


class Fixes(Base):
    def check(self, stage="build", name="demo"):
        code, o, _ = self.run_han("check", "--project", name, "--stage", stage)
        return code, json.loads(o)

    # 1
    def test_zero_requirements_and_zero_tasks_error(self):
        proj = self.make_project()
        (proj / "han" / "spec.md").write_text(
            "# s\nStatus: approved\n\n## Overview\nx\n\n## Requirements\nnone\n\n## Non-functional\nx\n\n## Open questions\nx\n")
        (proj / "han" / "tasks.md").write_text("# t\nStatus: approved\n\n## Tasks\nnone\n")
        errs = self.check("spec")[1]["errors"]
        self.assertTrue(any("spec.md: no requirements" in e for e in errs), errs)
        self.assertTrue(any("tasks.md: needs at least one task" in e for e in errs), errs)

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

    def test_new_without_git_exits_2_and_cleans_up(self):
        self.init_with_roots()
        with mock.patch.object(han.subprocess, "run", side_effect=FileNotFoundError(2, "No such file", "git")):
            code, _, err = self.run_han("new", "--name", "a", "--root", "personal")
        self.assertEqual(code, 2)
        self.assertIn("git", err)
        self.assertFalse((self.roots / "p" / "a").exists())
        self.assertEqual(self.ok("list"), [])

    # 3
    def test_done_requires_no_open_tasks(self):
        self.make_project(phase="building")
        code, _, err = self.run_han("phase", "--project", "demo", "--set", "done")
        self.assertEqual(code, 1)
        self.assertIn("2 open", err)
        self.assertEqual(self.phase_of("demo"), "building")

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
    def test_new_writes_gitignore_once(self):
        self.init_with_roots()
        proj = Path(self.ok("new", "--name", "g", "--root", "personal")["path"])
        lines = (proj / ".gitignore").read_text().splitlines()
        for want in (".DS_Store", ".env", ".env.*", "*.pem", "*.key", "__pycache__/", "node_modules/", "build/", "dist/", ".venv/"):
            self.assertIn(want, lines)
        pre = self.roots / "p" / "h"
        pre.mkdir(parents=True)
        self.ok("new", "--name", "h", "--root", "personal")
        self.assertTrue((pre / ".gitignore").is_file())

    # 7
    def test_task_colon_warning_and_duplicates(self):
        proj = self.make_project()
        (proj / "han" / "tasks.md").write_text(
            "# t\nStatus: approved\n\n## Tasks\n- [ ] T1: Scaffold (R1)\n- [x] T2: [P] Exit (R2)\n"
            "- [ ] Tx broken line\n- [ ] T3\n")
        code, res = self.check("spec")
        self.assertEqual(res["errors"], [], res)
        self.assertEqual(sum("does not parse" in w for w in res["warnings"]), 2, res["warnings"])
        self.assertEqual(self.check("build")[1]["open_tasks"], 1)
        (proj / "han" / "tasks.md").write_text(
            "# t\nStatus: approved\n\n## Tasks\n- [ ] T1 a (R1)\n- [ ] T1 b (R2)\n")
        self.assertTrue(any("duplicate task id T1" in e for e in self.check("spec")[1]["errors"]))


class Shipped(unittest.TestCase):
    """Uses the real templates/ and defaults/, not fixtures."""

    BRIEF = {"en": ["Problem", "Users", "Success signal", "Non-goals", "Risks and assumptions", "Alternatives"],
             "tr": ["Sorun", "Kullanıcılar", "Başarı işareti", "Kapsam dışı", "Riskler ve varsayımlar", "Alternatifler"]}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = mock.patch.dict(os.environ, {"HAN_HOME": str(self.tmp / "home"), "HAN_TODAY": "2026-01-02"})
        env.start()
        self.addCleanup(env.stop)

    def run_han(self, *argv):
        o, e = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
            code = han.main(list(argv))
        return code, o.getvalue(), e.getvalue()

    def ok(self, *argv):
        code, o, e = self.run_han(*argv)
        self.assertEqual(code, 0, e)
        return json.loads(o)

    @staticmethod
    def strip_comments(text):
        import re
        return re.sub(r"<!--.*?-->", "", text, flags=re.S)

    def setup_roots(self):
        self.ok("init")
        cfg = json.loads((self.tmp / "home" / "config.json").read_text())
        cfg["roots"] = [{"id": "personal", "path": str(self.tmp / "p"), "kind": "personal", "description": ""}]
        (self.tmp / "home" / "config.json").write_text(json.dumps(cfg))

    def fill(self, proj, lang):
        docs = proj / "han"
        for f in ("brief.md", "spec.md", "plan.md", "tasks.md"):
            t = (docs / f).read_text(encoding="utf-8")
            t = self.strip_comments(t)
            t = t.replace("Status: draft", "Status: approved", 1)
            if f == "brief.md":
                t = t.replace("Decision: ", "Decision: go")
            if f == "spec.md":
                h = han.REQUIREMENTS_HEADING[lang]
                t = t.replace(f"## {h}\n", f"## {h}\n### R1 Greets\n- WHEN a user runs it THEN it greets\n", 1)
            if f == "tasks.md":
                t = t.rstrip() + "\n- [ ] T1 [P] Build the greeter (R1)\n"
            (docs / f).write_text(t, encoding="utf-8")
        return docs

    def test_shipped_templates_pass_check_both_languages(self):
        self.setup_roots()
        for lang in ("en", "tr"):
            r = self.ok("new", "--name", f"p-{lang}", "--root", "personal", "--language", lang)
            proj = Path(r["path"])
            # Untouched template: spec stage must fail (no requirements, draft brief).
            code, o, _ = self.run_han("check", "--project", f"p-{lang}", "--stage", "spec")
            self.assertEqual(code, 1, lang)
            self.assertTrue(any("no requirements" in e for e in json.loads(o)["errors"]), lang)
            self.fill(proj, lang)
            for stage in ("brief", "spec", "build"):
                code, o, e = self.run_han("check", "--project", f"p-{lang}", "--stage", stage)
                self.assertEqual(code, 0, f"{lang} {stage}: {o}")
                self.assertEqual(json.loads(o)["errors"], [])
            self.ok("phase", "--project", f"p-{lang}", "--set", "brief-approved")
            self.ok("phase", "--project", f"p-{lang}", "--set", "spec-approved")
            self.ok("phase", "--project", f"p-{lang}", "--set", "building")

    def test_shipped_fast_lane_passes(self):
        self.setup_roots()
        for lang in ("en", "tr"):
            proj = Path(self.ok("new", "--name", f"f-{lang}", "--root", "personal", "--lane", "fast", "--language", lang)["path"])
            self.fill_fast(proj)
            code, o, _ = self.run_han("check", "--project", f"f-{lang}", "--stage", "build")
            self.assertEqual(code, 0, o)

    def fill_fast(self, proj):
        docs = proj / "han"
        for f in ("brief.md", "tasks.md"):
            t = self.strip_comments((docs / f).read_text(encoding="utf-8")).replace("Status: draft", "Status: approved", 1)
            if f == "brief.md":
                t = t.replace("Decision: ", "Decision: go")
            else:
                t = t.rstrip() + "\n- [ ] T1 Do it\n"
            (docs / f).write_text(t, encoding="utf-8")

    def test_default_roots_are_the_documented_placeholders(self):
        cfg = json.loads((han.DEFAULTS_DIR / "config.json").read_text())
        self.assertEqual([r["path"] for r in cfg["roots"]], ["~/projects/personal", "~/projects/work"])
        self.assertEqual([(r["id"], r["kind"]) for r in cfg["roots"]], [("personal", "personal"), ("work", "work")])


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
        self.init_with_roots()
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
