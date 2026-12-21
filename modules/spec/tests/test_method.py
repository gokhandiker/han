"""Tests of the built-in spec method module (modules/spec/tools/method.py), driven through its CLI like the core does."""
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
sys.path.insert(0, str(MODULE / "tools"))
sys.path.insert(0, str(MODULE.parent.parent / "tools"))
import han  # noqa: E402  (only to validate the module's output against Han's contracts)
import method  # noqa: E402

FIX = HERE / "fixtures"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = mock.patch.dict(os.environ, {"HAN_TODAY": "2026-01-02"})
        env.start()
        self.addCleanup(env.stop)

    def call(self, action, project, **fields):
        """Run `method.py ACTION` like the core: input.json in, output.json out. -> (exit code, output dict)"""
        contract = method.INPUT_CONTRACTS[action]
        inp, out = self.tmp / f"in-{action}.json", self.tmp / f"out-{action}.json"
        out.unlink(missing_ok=True)
        inp.write_text(json.dumps({"contract": contract, "project": str(project), **fields}))
        code = method.main([action, "--project", str(project), "--input", str(inp), "--output", str(out)])
        result = json.loads(out.read_text())
        out_contract = result["contract"]
        self.assertEqual(han.validate_contract(out_contract, result, project=fields.get("docs_base", str(project))), [], out_contract)
        return code, result

    def project(self, name="demo", lang="en", lane="standard", docs=("brief", "spec", "plan", "tasks"), state=True):
        proj = self.tmp / "projs" / name
        (proj / "han").mkdir(parents=True)
        for d in docs:
            shutil.copyfile(FIX / "docs" / lang / f"{d}.md", proj / "han" / f"{d}.md")
        if state:
            (proj / "han" / "method.json").write_text(json.dumps({"method": "spec", "lane": lane, "language": lang}))
        return proj

    def fast(self, name="f", lang="en"):
        return self.project(name, lang=lang, lane="fast", docs=("brief", "tasks"))

    def edit(self, proj, fname, old, new):
        p = proj / "han" / fname
        text = p.read_text()
        self.assertIn(old, text)
        p.write_text(text.replace(old, new))

    def gate(self, proj, to, approved=False):
        return self.call("gate", proj, to=to, approved_by_user=approved)[1]

    def report(self, proj):
        return self.call("report", proj)[1]


class Manifest(unittest.TestCase):
    def test_manifest_is_a_valid_define_module(self):
        m = json.loads((MODULE / "han-module.json").read_text())
        self.assertEqual(han.validate_manifest(m), [])
        self.assertEqual(han.guide_problems(m, MODULE), [])
        self.assertEqual(sorted(m["slots"][0]["guides"]), ["build", "define", "idea"])
        self.assertEqual(m["slots"][0]["plugin_stages"], ["idea", "spec"])
        slot = m["slots"][0]
        self.assertEqual((m["name"], slot["slot"], slot["lanes"], slot["default_lane"]), ("spec", "define", ["standard", "fast"], "standard"))
        self.assertNotIn("platforms", slot)


class Report(Base):
    def test_unresolved_question_is_an_error_for_spec_approval(self):
        proj = self.project()
        p = proj / "han" / "plan.md"
        p.write_text(p.read_text() + "\n[QUESTION] which db?\n")
        res = self.gate(proj, "spec-approved", approved=True)
        self.assertFalse(res["ok"])
        self.assertTrue(any("plan.md" in e and "[QUESTION]" in e for e in res["errors"]))
        rep = self.report(proj)
        self.assertFalse(rep["ready"])

    def test_fixture_report(self):
        for lang in ("en", "tr"):
            rep = self.report(self.project(f"p-{lang}", lang=lang))
            self.assertEqual((rep["method"], rep["stage"], rep["lane"], rep["ready"]), ("spec", "spec-approved", "standard", True), lang)
            self.assertEqual(rep["stages"], ["idea", "brief-approved", "spec-approved"])
            self.assertEqual(rep["gate"], {"ok": True, "errors": [], "warnings": [], "open_items": 2})
            self.assertEqual([r["id"] for r in rep["requirements"]], ["R1", "R2"])
            self.assertEqual(rep["requirements"][0]["title"], rep["requirements"][0]["title"].strip())
            self.assertEqual([a["id"] for r in rep["requirements"] for a in r["acceptance"]], ["R1.1", "R2.1"])
            self.assertTrue(rep["requirements"][0]["acceptance"][0]["text"].startswith("WHEN"))
            self.assertEqual(rep["docs"], {"how": "han/plan.md", "decisions": "han/decisions.md",
                                           "context": ["han/brief.md", "han/spec.md"],
                                           "all": ["han/brief.md", "han/spec.md", "han/plan.md", "han/tasks.md", "han/decisions.md",
                                                   "han/method.json"]})
            self.assertEqual(rep["next"], {"text": "Run /han:build", "command": "/han:build"})
            self.assertEqual(rep["status_line"], "spec approved, 1/3 tasks done")

    def test_acceptance_ids_follow_scenario_order(self):
        proj = self.project()
        self.edit(proj, "spec.md", "- WHEN a user runs it THEN it greets\n",
                  "- WHEN a user runs it THEN it greets\n- WHEN a user runs it twice THEN it greets twice\n- WHEN x THEN y\n")
        rep = self.report(proj)
        self.assertEqual([a["id"] for a in rep["requirements"][0]["acceptance"]], ["R1.1", "R1.2", "R1.3"])
        self.assertEqual(rep["requirements"][0]["title"], "Greet")

    def test_tasks_parse_parallel_refs_and_owns(self):
        proj = self.project()
        (proj / "han" / "tasks.md").write_text(
            "# t\nStatus: approved\n\n## Tasks\n"
            "- [x] T1: Scaffold `src/app.py` and `tests/test_app.py` (R1)\n"
            "- [ ] T2 [P] Exit handling in `README.md`, not `a b` or `plain` (R1, R2)\n"
            "- [ ] T3 [P] No refs, no paths\n")
        tasks = self.report(proj)["tasks"]
        self.assertEqual(tasks[0], {"id": "T1", "text": "Scaffold `src/app.py` and `tests/test_app.py`", "parallel": False,
                                    "refs": ["R1"], "done": True, "owns": ["src/app.py", "tests/test_app.py"]})
        self.assertEqual((tasks[1]["parallel"], tasks[1]["refs"], tasks[1]["owns"]), (True, ["R1", "R2"], ["README.md"]))
        self.assertEqual((tasks[2]["refs"], tasks[2]["owns"], tasks[2]["done"]), ([], [], False))

    def test_stage_is_derived_from_the_documents(self):
        proj = self.project()
        self.assertEqual(self.report(proj)["stage"], "spec-approved")
        self.edit(proj, "plan.md", "Status: approved", "Status: draft")
        rep = self.report(proj)
        self.assertEqual((rep["stage"], rep["ready"], rep["next"]["command"]), ("brief-approved", False, "/han:spec"))
        self.edit(proj, "brief.md", "Decision: go", "Decision: park")
        rep = self.report(proj)
        self.assertEqual((rep["stage"], rep["next"]["command"]), ("idea", "/han:idea"))
        self.edit(proj, "brief.md", "Decision: park", "Decision: go")
        self.edit(proj, "brief.md", "Status: approved", "Status: draft")
        self.assertEqual(self.report(proj)["stage"], "idea")

    def test_gate_in_the_report_looks_at_the_next_stage(self):
        proj = self.project()
        self.edit(proj, "plan.md", "Status: approved", "Status: draft")
        rep = self.report(proj)
        self.assertEqual((rep["stage"], rep["ready"], rep["gate"]["ok"]), ("brief-approved", False, True))
        self.edit(proj, "spec.md", "- WHEN a user runs it THEN it greets", "no scenario")
        rep = self.report(proj)
        self.assertFalse(rep["gate"]["ok"])
        self.assertTrue(any("R1" in e for e in rep["gate"]["errors"]))
        shutil.copyfile(FIX / "docs" / "en" / "plan.md", proj / "han" / "plan.md")
        self.edit(proj, "brief.md", "Status: approved", "Status: draft")
        rep = self.report(proj)
        self.assertEqual(rep["stage"], "idea")
        self.assertTrue(rep["gate"]["ok"])

    def test_report_never_crashes_on_missing_documents(self):
        proj = self.project(docs=())
        rep = self.report(proj)
        self.assertEqual((rep["stage"], rep["ready"], rep["requirements"], rep["tasks"]), ("idea", False, [], []))
        self.assertTrue(any("brief.md: file not found" in e for e in rep["gate"]["errors"]))

    def test_open_items_count_open_tasks_and_questions(self):
        proj = self.project()
        p = proj / "han" / "spec.md"
        p.write_text(p.read_text() + "\n[QUESTION] open?\n")
        rep = self.report(proj)
        self.assertEqual(rep["gate"]["open_items"], 3)
        self.assertFalse(rep["ready"])

    def test_state_fallback_for_projects_without_method_json(self):
        proj = self.project(state=False)
        self.assertEqual(self.report(proj)["lane"], "standard")
        f = self.project("f", lang="tr", docs=("brief", "tasks"), state=False)
        rep = self.report(f)
        self.assertEqual((rep["lane"], rep["stages"]), ("fast", ["idea", "brief-approved"]))

    def test_legacy_lane_name_full_is_standard(self):
        proj = self.project()
        (proj / "han" / "method.json").write_text(json.dumps({"lane": "full", "language": "en"}))
        self.assertEqual(self.report(proj)["lane"], "standard")


class Check(Base):
    """The original document checks, reached through gate/report."""

    def build(self, proj):
        return self.gate(proj, "build")

    def test_all_pass_both_languages(self):
        for lang in ("en", "tr"):
            proj = self.project(f"p-{lang}", lang=lang)
            for to in ("brief-approved", "spec-approved", "build"):
                res = self.gate(proj, to)
                self.assertEqual((res["ok"], res["errors"]), (True, []), f"{lang} {to}")
            self.assertEqual(self.gate(proj, "build")["stage"], "spec-approved")

    def test_language_comes_from_state_not_files(self):
        proj = self.project("x", lang="en")
        shutil.copyfile(FIX / "docs" / "tr" / "brief.md", proj / "han" / "brief.md")
        res = self.build(proj)
        self.assertFalse(res["ok"])
        self.assertTrue(any("Problem" in e for e in res["errors"]))

    def test_brief_failures(self):
        proj = self.project()
        shutil.copyfile(FIX / "docs-failing" / "brief-missing-heading.md", proj / "han" / "brief.md")
        res = self.gate(proj, "brief-approved")
        self.assertFalse(res["ok"])
        self.assertTrue(any("'## Users'" in e for e in res["errors"]))

    def test_brief_out_of_order_missing_status_and_decision(self):
        proj = self.project()
        text = (proj / "han" / "brief.md").read_text()
        text = text.replace("Status: approved\n", "").replace("Decision: go", "")
        text = text.replace("## Problem", "## TMP").replace("## Users", "## Problem").replace("## TMP", "## Users")
        (proj / "han" / "brief.md").write_text(text)
        errs = self.gate(proj, "brief-approved")["errors"]
        self.assertTrue(any("out of order" in e for e in errs))
        self.assertTrue(any("Status" in e for e in errs))
        self.assertTrue(any("Decision" in e for e in errs))

    def test_brief_file_missing(self):
        self.assertFalse(self.gate(self.project(docs=()), "brief-approved")["ok"])

    def test_build_requires_approved_go_brief(self):
        proj = self.project()
        self.edit(proj, "brief.md", "Status: approved", "Status: draft")
        self.assertIn("brief.md: Status must be approved", self.build(proj)["errors"])
        self.edit(proj, "brief.md", "Status: draft", "Status: approved")
        self.edit(proj, "brief.md", "Decision: go", "Decision: park")
        self.assertIn("brief.md: Decision is park, must be go", self.build(proj)["errors"])
        self.assertIn("brief.md: Decision is park, must be go", self.gate(proj, "brief-approved")["errors"])

    def test_spec_missing_scenario(self):
        proj = self.project()
        shutil.copyfile(FIX / "docs-failing" / "spec-no-scenario.md", proj / "han" / "spec.md")
        self.assertTrue(any("R1" in e and "scenario" in e for e in self.build(proj)["errors"]))

    def test_scenario_without_then_does_not_count(self):
        proj = self.project(lang="tr")
        self.edit(proj, "spec.md", "THEN selam verir", "selam verir")
        self.assertTrue(any("R1" in e for e in self.build(proj)["errors"]))

    def test_duplicate_requirement_id(self):
        proj = self.project()
        self.edit(proj, "spec.md", "### R2 Exit", "### R1 Exit")
        self.assertTrue(any("duplicate" in e for e in self.build(proj)["errors"]))

    def test_task_unknown_requirement(self):
        proj = self.project()
        shutil.copyfile(FIX / "docs-failing" / "tasks-unknown-ref.md", proj / "han" / "tasks.md")
        self.assertTrue(any("unknown requirement R9" in e for e in self.build(proj)["errors"]))

    def test_uncovered_requirement_is_warning(self):
        proj = self.project()
        self.edit(proj, "tasks.md", "(R2)", "(R1)")
        self.edit(proj, "tasks.md", "(R1, R2)", "(R1)")
        res = self.build(proj)
        self.assertEqual((res["ok"], res["errors"]), (True, []))
        self.assertTrue(any("R2" in w for w in res["warnings"]))

    def test_build_blocked_by_question_in_either_language(self):
        for lang in ("en", "tr"):
            proj = self.project(f"q-{lang}", lang=lang)
            p = proj / "han" / "spec.md"
            p.write_text(p.read_text() + "\n[QUESTION] open?\n")
            res = self.build(proj)
            self.assertFalse(res["ok"])
            self.assertTrue(any("[QUESTION]" in e for e in res["errors"]))
            spec = self.gate(proj, "spec-approved", approved=True)
            self.assertFalse(spec["ok"], "approval covers the final text")
            self.assertTrue(any("[QUESTION]" in e for e in spec["errors"]))

    def test_build_requires_approved_spec_and_plan(self):
        proj = self.project()
        self.edit(proj, "plan.md", "Status: approved", "Status: draft")
        res = self.build(proj)
        self.assertEqual([e for e in res["errors"] if "plan.md" in e], ["plan.md: Status must be approved"])

    def test_zero_requirements_and_zero_tasks_error(self):
        proj = self.project()
        (proj / "han" / "spec.md").write_text(
            "# s\nStatus: approved\n\n## Overview\nx\n\n## Requirements\nnone\n\n## Non-functional\nx\n\n## Open questions\nx\n")
        (proj / "han" / "tasks.md").write_text("# t\nStatus: approved\n\n## Tasks\nnone\n")
        errs = self.build(proj)["errors"]
        self.assertTrue(any("spec.md: no requirements" in e for e in errs), errs)
        self.assertTrue(any("tasks.md: needs at least one task" in e for e in errs), errs)

    def test_task_colon_warning_and_duplicates(self):
        proj = self.project()
        (proj / "han" / "tasks.md").write_text(
            "# t\nStatus: approved\n\n## Tasks\n- [ ] T1: Scaffold (R1)\n- [x] T2: [P] Exit (R2)\n"
            "- [ ] Tx broken line\n- [ ] T3\n")
        res = self.build(proj)
        self.assertEqual(res["errors"], [], res)
        self.assertEqual(sum("does not parse" in w for w in res["warnings"]), 2, res["warnings"])
        self.assertEqual(self.report(proj)["gate"]["open_items"], 1)
        (proj / "han" / "tasks.md").write_text("# t\nStatus: approved\n\n## Tasks\n- [ ] T1 a (R1)\n- [ ] T1 b (R2)\n")
        self.assertTrue(any("duplicate task id T1" in e for e in self.build(proj)["errors"]))

    def test_fast_lane_build(self):
        proj = self.fast()
        res = self.build(proj)
        self.assertEqual((res["ok"], res["stage"]), (True, "brief-approved"))
        self.assertEqual(self.report(proj)["gate"]["open_items"], 2)
        self.assertFalse(self.gate(proj, "spec-approved")["ok"])
        self.assertIn("fast lane projects have no spec stage", self.gate(proj, "spec-approved")["errors"])
        self.edit(proj, "brief.md", "Status: approved", "Status: draft")
        self.assertFalse(self.build(proj)["ok"])
        self.edit(proj, "brief.md", "Status: draft", "Status: approved")
        (proj / "han" / "tasks.md").write_text("# t\nStatus: approved\n\n## Tasks\nnone\n")
        self.assertTrue(any("at least one task" in e for e in self.build(proj)["errors"]))
        (proj / "han" / "tasks.md").unlink()
        self.assertFalse(self.build(proj)["ok"])

    def test_fast_lane_needs_a_success_signal(self):
        proj = self.fast()
        self.edit(proj, "brief.md", "## Success signal\nText.", "## Success signal\n<!-- only a comment -->\n")
        self.assertTrue(any("success signal is empty" in e for e in self.build(proj)["errors"]))
        rep = self.report(proj)
        self.assertEqual((rep["ready"], rep["requirements"]), (False, []))

    def test_fast_lane_requirements_come_from_the_success_signal(self):
        proj = self.fast()
        self.edit(proj, "brief.md", "## Success signal\nText.", "## Success signal\n- It prints a report\n- It exits 0\n")
        rep = self.report(proj)
        self.assertTrue(rep["ready"])
        self.assertEqual(rep["docs"]["how"], "han/brief.md")
        self.assertEqual(rep["requirements"], [{"id": "R1", "title": "Success signal", "acceptance": [
            {"id": "R1.1", "text": "It prints a report"}, {"id": "R1.2", "text": "It exits 0"}]}])
        self.assertEqual(rep["docs"]["all"], ["han/brief.md", "han/tasks.md", "han/decisions.md", "han/method.json"])
        self.assertEqual(rep["docs"]["context"], ["han/brief.md"])

    def test_done_gate_needs_every_task_done(self):
        proj = self.project()
        res = self.gate(proj, "done")
        self.assertFalse(res["ok"])
        self.assertTrue(any("2 open task(s) in tasks.md: T2, T3" in e for e in res["errors"]))
        p = proj / "han" / "tasks.md"
        p.write_text(p.read_text().replace("- [ ]", "- [x]"))
        self.assertTrue(self.gate(proj, "done")["ok"])


class Gate(Base):
    def drafts(self, proj, *files):
        for f in files:
            self.edit(proj, f, "Status: approved", "Status: draft")

    def status(self, proj, f):
        return (proj / "han" / f).read_text().splitlines()[1]

    def test_approval_is_the_users(self):
        proj = self.project()
        self.drafts(proj, "brief.md", "spec.md", "plan.md", "tasks.md")
        res = self.gate(proj, "brief-approved")
        self.assertEqual((res["ok"], res["errors"], res["stage"]), (False, [method.APPROVAL_ERROR], "idea"))
        self.assertEqual(self.status(proj, "brief.md"), "Status: draft")
        code, res = self.call("gate", proj, to="brief-approved", approved_by_user=True)
        self.assertEqual((code, res["ok"], res["stage"]), (0, True, "brief-approved"))
        self.assertEqual(self.status(proj, "brief.md"), "Status: approved")
        self.assertEqual(self.status(proj, "spec.md"), "Status: draft")

    def test_structural_errors_come_before_the_approval_error(self):
        proj = self.project()
        self.drafts(proj, "brief.md")
        self.edit(proj, "brief.md", "Decision: go", "Decision: drop")
        code, res = self.call("gate", proj, to="brief-approved", approved_by_user=True)
        self.assertEqual((code, res["ok"]), (1, False))
        self.assertEqual(res["errors"], ["brief.md: Decision is drop, must be go"])
        self.assertEqual(self.status(proj, "brief.md"), "Status: draft")

    def test_spec_approval_marks_spec_plan_and_tasks(self):
        proj = self.project()
        self.drafts(proj, "spec.md", "plan.md", "tasks.md")
        self.assertEqual(self.report(proj)["stage"], "brief-approved")
        res = self.gate(proj, "spec-approved")
        self.assertEqual(res["errors"], [method.APPROVAL_ERROR])
        res = self.gate(proj, "spec-approved", approved=True)
        self.assertEqual((res["ok"], res["stage"]), (True, "spec-approved"))
        for f in ("spec.md", "plan.md", "tasks.md"):
            self.assertEqual(self.status(proj, f), "Status: approved", f)

    def test_failed_approval_changes_nothing(self):
        proj = self.project()
        self.drafts(proj, "spec.md", "plan.md", "tasks.md")
        self.edit(proj, "spec.md", "- WHEN a user runs it THEN it greets", "no scenario")
        res = self.gate(proj, "spec-approved", approved=True)
        self.assertFalse(res["ok"])
        self.assertTrue(any("R1" in e for e in res["errors"]))
        self.assertEqual(self.status(proj, "spec.md"), "Status: draft")

    def test_stages_cannot_be_skipped(self):
        proj = self.project()
        self.drafts(proj, "brief.md", "spec.md", "plan.md")
        res = self.gate(proj, "spec-approved", approved=True)
        self.assertEqual(res["errors"], ["cannot move from idea to spec-approved: would skip brief-approved"])
        self.assertEqual(self.status(proj, "spec.md"), "Status: draft")

    def test_reopening_a_stage_resets_later_documents_only_with_approval(self):
        proj = self.project()
        res = self.gate(proj, "brief-approved")
        self.assertEqual((res["ok"], res["stage"]), (True, "spec-approved"))
        self.assertTrue(any("needs approved_by_user" in w for w in res["warnings"]))
        self.assertEqual(self.status(proj, "spec.md"), "Status: approved")
        res = self.gate(proj, "brief-approved", approved=True)
        self.assertEqual((res["ok"], res["stage"]), (True, "brief-approved"))
        for f in ("spec.md", "plan.md", "tasks.md"):
            self.assertEqual(self.status(proj, f), "Status: draft", f)
        self.assertEqual(self.status(proj, "brief.md"), "Status: approved")
        res = self.gate(proj, "idea", approved=True)
        self.assertEqual(res["stage"], "idea")
        self.assertEqual(self.status(proj, "brief.md"), "Status: draft")

    def test_fast_lane_approval(self):
        proj = self.fast()
        self.drafts(proj, "brief.md", "tasks.md")
        res = self.gate(proj, "brief-approved", approved=True)
        self.assertEqual((res["ok"], res["stage"]), (True, "brief-approved"))
        self.assertTrue(self.report(proj)["ready"])
        self.assertEqual(self.status(proj, "tasks.md"), "Status: approved")
        self.assertEqual(self.status(proj, "brief.md"), "Status: approved")

    def test_fast_lane_approval_refused_without_tasks(self):
        proj = self.fast()
        self.drafts(proj, "brief.md")
        (proj / "han" / "tasks.md").write_text("# t\nStatus: draft\n\n## Tasks\nnone\n")
        res = self.gate(proj, "brief-approved", approved=True)
        self.assertTrue(any("at least one task" in e for e in res["errors"]))
        self.assertEqual(self.status(proj, "brief.md"), "Status: draft")

    def test_legacy_stage_names_are_accepted_as_targets(self):
        proj = self.project()
        self.assertTrue(self.gate(proj, "brief")["ok"])
        self.assertTrue(self.gate(proj, "spec")["ok"])
        self.assertEqual(self.gate(proj, "spec")["stage"], "spec-approved")

    def test_unknown_target(self):
        res = self.gate(self.project(), "tomorrow")
        self.assertFalse(res["ok"])
        self.assertIn("unknown target 'tomorrow'", res["errors"][0])

    def test_gate_exit_code_follows_ok(self):
        proj = self.project()
        self.assertEqual(self.call("gate", proj, to="build", approved_by_user=False)[0], 0)
        self.edit(proj, "plan.md", "Status: approved", "Status: draft")
        self.assertEqual(self.call("gate", proj, to="build", approved_by_user=False)[0], 1)


class Update(Base):
    def update(self, proj, *actions):
        return self.call("update", proj, actions=list(actions))

    def test_task_done_and_reopen(self):
        proj = self.project()
        code, res = self.update(proj, {"type": "task_done", "id": "T2"}, {"type": "task_reopen", "id": "T1"})
        self.assertEqual((code, res["ok"], res["applied"]), (0, True, 2))
        text = (proj / "han" / "tasks.md").read_text()
        self.assertIn("- [ ] T1 Scaffold (R1)", text)
        self.assertIn("- [x] T2 [P] Exit handling (R2)", text)
        self.assertIn("- [ ] T3 [P] Docs (R1, R2)", text)

    def test_task_ids_match_exactly_and_colon_form_works(self):
        proj = self.project()
        (proj / "han" / "tasks.md").write_text(
            "# t\nStatus: approved\n\n## Tasks\n- [ ] T10 ten (R1)\n- [ ] T1: one (R1)\n- [ ] T2 [P] two (R2)\n")
        self.assertEqual(self.update(proj, {"type": "task_done", "id": "T1"})[0], 0)
        text = (proj / "han" / "tasks.md").read_text()
        self.assertIn("- [ ] T10 ten", text)
        self.assertIn("- [x] T1: one", text)

    def test_unknown_task_applies_nothing(self):
        proj = self.project()
        before = (proj / "han" / "tasks.md").read_text()
        code, res = self.update(proj, {"type": "task_done", "id": "T2"}, {"type": "task_done", "id": "T9"})
        self.assertEqual((code, res["ok"], res["applied"]), (1, False, 0))
        self.assertIn("task T9 not found", res["errors"][0])
        self.assertEqual((proj / "han" / "tasks.md").read_text(), before)

    def test_decision_is_appended(self):
        proj = self.project()
        (proj / "han" / "decisions.md").write_text("# d\n\n<!-- format -->\n")
        self.update(proj, {"type": "decision", "text": "Use stdlib only"},
                    {"type": "decision", "text": "Pick JSON\nContext: YAML needs a dependency.\nDecision: JSON."})
        text = (proj / "han" / "decisions.md").read_text()
        self.assertIn("## 2026-01-02 - Use stdlib only\nDecision: Use stdlib only\n", text)
        self.assertIn("## 2026-01-02 - Pick JSON\nContext: YAML needs a dependency.\nDecision: JSON.\n", text)
        self.assertTrue(text.startswith("# d\n"))

    def test_note_only_into_project_documents(self):
        proj = self.project()
        code, res = self.update(proj, {"type": "note", "doc": "han/plan.md", "text": "Added a cache."})
        self.assertEqual(code, 0)
        self.assertTrue((proj / "han" / "plan.md").read_text().endswith("Added a cache.\n"))
        code, res = self.update(proj, {"type": "note", "doc": "han/spec.md", "text": "x"},
                                {"type": "note", "doc": "README.md", "text": "x"})
        self.assertEqual((code, res["applied"]), (1, 0))
        self.assertIn("is not one of", res["errors"][0])
        fast = self.fast()
        self.assertEqual(self.update(fast, {"type": "note", "doc": "han/plan.md", "text": "x"})[0], 1)

    def test_missing_files_are_reported(self):
        proj = self.project(docs=("brief", "spec", "plan"))
        code, res = self.update(proj, {"type": "task_done", "id": "T1"}, {"type": "decision", "text": "x"})
        self.assertEqual(code, 1)
        self.assertEqual(len(res["errors"]), 2)

    def test_updates_flow_into_the_report(self):
        proj = self.project()
        self.update(proj, {"type": "task_done", "id": "T2"}, {"type": "task_done", "id": "T3"})
        rep = self.report(proj)
        self.assertEqual((rep["gate"]["open_items"], rep["status_line"]), (0, "spec approved, 3/3 tasks done"))


class Scaffold(Base):
    def scaffold(self, lang="en", lane="standard", name="demo", kind="personal"):
        proj = self.tmp / f"new-{lang}-{lane}"
        proj.mkdir()
        code, res = self.call("scaffold", proj, name=name, language=lang, lane=lane, kind=kind)
        return proj, code, res

    def strip_comments(self, text):
        return re.sub(r"<!--.*?-->", "", text, flags=re.S)

    def test_existing_adds_current_state_to_the_brief_only(self):
        for lang, heading in (("en", "## Current state"), ("tr", "## Mevcut durum")):
            plain, _, _ = self.scaffold(lang)
            self.assertNotIn(heading, (plain / "han" / "brief.md").read_text(encoding="utf-8"))
            self.assertNotIn("han:existing", (plain / "han" / "brief.md").read_text(encoding="utf-8"))
            proj = self.tmp / f"ex-{lang}"
            proj.mkdir()
            code, res = self.call("scaffold", proj, name="demo", language=lang, lane="standard", kind="work",
                                  existing=True, archives=["han/archive/2026-01-01-a", "han/archive/2026-01-02-b"])
            self.assertEqual((code, res["status"]), (0, "ok"))
            brief = (proj / "han" / "brief.md").read_text(encoding="utf-8")
            self.assertIn(heading, brief)
            self.assertIn("- `han/archive/2026-01-02-b`", brief)
            self.assertNotIn("han:existing", brief)
            self.assertNotIn("{{", brief)
            self.assertNotIn("Current state", (proj / "han" / "spec.md").read_text(encoding="utf-8"))
            code, rep = self.call("report", proj)
            self.assertFalse(any("heading" in e for e in rep["gate"]["errors"]), rep["gate"]["errors"])

    def test_documents_live_under_docs_base_when_given(self):
        code_dir, ws = self.tmp / "code", self.tmp / "ws"
        code_dir.mkdir()
        ws.mkdir()
        code, res = self.call("scaffold", code_dir, name="demo", language="en", lane="standard", kind="work",
                              existing=True, docs_base=str(ws))
        self.assertEqual((code, res["status"]), (0, "ok"))
        self.assertTrue((ws / "han" / "brief.md").is_file())
        self.assertFalse((code_dir / "han").exists())
        code, rep = self.call("report", code_dir, docs_base=str(ws))
        self.assertEqual(rep["stage"], "idea")
        self.assertEqual(sorted(p.name for p in code_dir.iterdir()), [])

    def test_existing_keeps_a_present_decisions_document(self):
        proj = self.tmp / "keep"
        (proj / "han").mkdir(parents=True)
        (proj / "han" / "decisions.md").write_text("# kept\n", encoding="utf-8")
        code, res = self.call("scaffold", proj, name="demo", language="en", lane="standard", kind="work", existing=True)
        self.assertEqual((code, res["status"]), (0, "ok"))
        self.assertIn("han/decisions.md", res["files"])
        self.assertEqual((proj / "han" / "decisions.md").read_text(encoding="utf-8"), "# kept\n")
        code, res = self.call("scaffold", proj, name="demo", language="en", lane="standard", kind="work")
        self.assertEqual(res["status"], "fail")

    def fill(self, proj, lang, lane):
        docs = proj / "han"
        for f in ("brief.md", "spec.md", "plan.md", "tasks.md"):
            if not (docs / f).exists():
                continue
            t = self.strip_comments((docs / f).read_text(encoding="utf-8")).replace("Status: draft", "Status: approved", 1)
            if f == "brief.md":
                t = t.replace("Decision: ", "Decision: go")
                if lane == "fast":
                    h = method.SUCCESS_HEADING[lang]
                    t = t.replace(f"## {h}\n", f"## {h}\nIt works.\n", 1)
            if f == "spec.md":
                h = method.REQUIREMENTS_HEADING[lang]
                t = t.replace(f"## {h}\n", f"## {h}\n### R1 Greets\n- WHEN a user runs it THEN it greets\n", 1)
            if f == "tasks.md":
                ref = " (R1)" if lane == "standard" else ""
                t = t.rstrip() + f"\n- [ ] T1 [P] Build the greeter{ref}\n"
            (docs / f).write_text(t, encoding="utf-8")

    def test_standard_lane_files_and_state(self):
        for lang in ("en", "tr"):
            proj, code, res = self.scaffold(lang)
            self.assertEqual((code, res["status"], res["stage"], res["lane"]), (0, "ok", "idea", "standard"))
            self.assertEqual(res["files"], ["han/brief.md", "han/spec.md", "han/plan.md", "han/tasks.md", "han/decisions.md", "han/method.json"])
            self.assertEqual(json.loads((proj / "han" / "method.json").read_text()), {"method": "spec", "lane": "standard", "language": lang})
            brief = (proj / "han" / "brief.md").read_text()
            self.assertIn("# demo", brief)
            self.assertNotIn("{{", brief)
            self.assertEqual(brief.splitlines()[1], "Status: draft")

    def test_fast_lane_has_no_spec_or_plan(self):
        proj, code, res = self.scaffold("tr", "fast")
        self.assertEqual(res["files"], ["han/brief.md", "han/tasks.md", "han/decisions.md", "han/method.json"])
        self.assertFalse((proj / "han" / "spec.md").exists() or (proj / "han" / "plan.md").exists())
        self.assertIn("## Sorun", (proj / "han" / "brief.md").read_text())

    def test_untouched_templates_are_not_ready_and_fail_the_spec_gate(self):
        for lang in ("en", "tr"):
            proj, _, _ = self.scaffold(lang)
            rep = self.report(proj)
            self.assertEqual((rep["stage"], rep["ready"], rep["requirements"]), ("idea", False, []))
            res = self.gate(proj, "brief-approved", approved=True)
            self.assertFalse(res["ok"])
            self.assertTrue(any("Decision" in e for e in res["errors"]))
            self.assertTrue(any("no requirements" in e for e in self.gate(proj, "build")["errors"]), lang)

    def test_filled_templates_pass_every_gate_and_walk_the_stages(self):
        for lang in ("en", "tr"):
            for lane in ("standard", "fast"):
                proj, _, _ = self.scaffold(lang, lane)
                self.fill(proj, lang, lane)
                for f in ("brief.md", "spec.md", "plan.md", "tasks.md"):
                    if (proj / "han" / f).exists():
                        self.edit(proj, f, "Status: approved", "Status: draft")
                self.assertEqual(self.report(proj)["stage"], "idea")
                self.assertTrue(self.gate(proj, "brief-approved", approved=True)["ok"], (lang, lane))
                if lane == "standard":
                    self.assertTrue(self.gate(proj, "spec-approved", approved=True)["ok"], (lang, lane))
                rep = self.report(proj)
                self.assertTrue(rep["ready"], (lang, lane, rep["gate"]))
                self.assertEqual(rep["requirements"][0]["acceptance"][0]["id"], "R1.1")
                self.assertTrue(self.gate(proj, "build")["ok"])

    def test_refuses_to_overwrite_and_bad_lane(self):
        proj, _, _ = self.scaffold()
        code, res = self.call("scaffold", proj, name="demo", language="en", lane="standard", kind="personal")
        self.assertEqual((code, res["status"]), (1, "fail"))
        self.assertIn("already exists", res["summary"])
        other = self.tmp / "other"
        other.mkdir()
        code, res = self.call("scaffold", other, name="demo", language="en", lane="turbo", kind="personal")
        self.assertEqual((code, res["status"]), (1, "fail"))
        self.assertFalse((other / "han").exists())

    def test_legacy_lane_name_is_accepted(self):
        proj, code, res = self.scaffold(lane="full")
        self.assertEqual((code, res["lane"]), (0, "standard"))


class Cli(Base):
    def test_wrong_contract_or_missing_files_exit_2(self):
        import contextlib
        import io
        stack = contextlib.ExitStack()
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.addCleanup(stack.close)
        proj = self.project()
        inp, out = self.tmp / "i.json", self.tmp / "o.json"
        inp.write_text(json.dumps({"contract": "define-gate/v1", "project": str(proj)}))
        self.assertEqual(method.main(["report", "--project", str(proj), "--input", str(inp), "--output", str(out)]), 2)
        self.assertEqual(method.main(["report", "--project", str(proj), "--input", str(self.tmp / "nope.json"), "--output", str(out)]), 2)
        inp.write_text(json.dumps({"contract": "define-report-request/v1", "project": str(proj)}))
        self.assertEqual(method.main(["report", "--project", str(self.tmp / "nope"), "--input", str(inp), "--output", str(out)]), 2)
        self.assertFalse(out.exists())

    def test_runs_as_a_subprocess_with_the_manifest_argv(self):
        import subprocess
        proj = self.project()
        manifest = json.loads((MODULE / "han-module.json").read_text())
        argv = han.substitute(manifest["slots"][0]["entry"]["argv"], {
            "${MODULE_ROOT}": str(MODULE), "{input}": str(self.tmp / "i.json"), "{output}": str(self.tmp / "o.json"),
            "{action}": "report", "{project}": str(proj)})
        (self.tmp / "i.json").write_text(json.dumps({"contract": "define-report-request/v1", "project": str(proj)}))
        done = subprocess.run(argv, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads((self.tmp / "o.json").read_text())["method"], "spec")


if __name__ == "__main__":
    unittest.main()
