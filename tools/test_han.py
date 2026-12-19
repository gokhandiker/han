import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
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
        self.assertEqual(sorted(r["created"]), ["config.json", "plugins.json", "projects.json"])
        (self.home / "config.json").write_text('{"language": "tr"}')
        r = self.ok("init")
        self.assertEqual(r["created"], [])
        self.assertEqual(json.loads((self.home / "config.json").read_text())["language"], "tr")

    def test_init_missing_defaults(self):
        with mock.patch.object(han, "DEFAULTS_DIR", self.tmp / "nope"):
            r = self.ok("init")
        self.assertEqual(r["created"], ["projects.json"])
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
