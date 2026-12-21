"""Tests of the built-in quick method module (modules/quick/tools/method.py), driven through its CLI like the core does."""
import json
import os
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

GOOD_EN = """# demo — scope
Status: draft

## Goal
Print a greeting from the command line.

## Acceptance
- A1: running the tool prints "hello"
- A2: running it with --name Ada prints "hello Ada"

## Tasks
- [ ] T1 [P] Write `src/greet.py` with tests (A1, A2)
- [ ] T2 Add a README (A1)

## Notes
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = mock.patch.dict(os.environ, {"HAN_TODAY": "2026-01-02"})
        env.start()
        self.addCleanup(env.stop)
        self.proj = self.tmp / "demo"
        (self.proj / "han").mkdir(parents=True)

    def call(self, action, **fields):
        contract = method.INPUT_CONTRACTS[action]
        inp, out = self.tmp / f"in-{action}.json", self.tmp / f"out-{action}.json"
        out.unlink(missing_ok=True)
        inp.write_text(json.dumps({"contract": contract, "project": str(self.proj), **fields}))
        code = method.main([action, "--project", str(self.proj), "--input", str(inp), "--output", str(out)])
        result = json.loads(out.read_text())
        self.assertEqual(han.validate_contract(result["contract"], result, project=fields.get("docs_base", str(self.proj))), [], result["contract"])
        return code, result

    def scope(self, text=GOOD_EN):
        (self.proj / "han" / "scope.md").write_text(text, encoding="utf-8")

    def text(self):
        return (self.proj / "han" / "scope.md").read_text(encoding="utf-8")

    def gate(self, to, approved=False):
        return self.call("gate", to=to, approved_by_user=approved)


class Scaffold(Base):
    def test_scaffold_both_languages(self):
        for lang, heading in (("en", "## Goal"), ("tr", "## Amaç")):
            shutil.rmtree(self.proj / "han")
            code, r = self.call("scaffold", name="demo", language=lang, lane="standard", kind="personal")
            self.assertEqual((code, r["status"], r["files"], r["stage"]), (0, "ok", ["han/scope.md"], "draft"))
            text = self.text()
            self.assertIn(heading, text)
            self.assertIn("# demo", text)
            self.assertNotIn("{{", text)

    def test_existing_adds_current_state_and_stays_valid(self):
        for lang, heading in (("en", "## Current state"), ("tr", "## Mevcut durum")):
            shutil.rmtree(self.proj / "han")
            self.call("scaffold", name="demo", language=lang, lane="standard", kind="personal")
            self.assertNotIn(heading, self.text())
            self.assertNotIn("han:existing", self.text())
            shutil.rmtree(self.proj / "han")
            code, r = self.call("scaffold", name="demo", language=lang, lane="standard", kind="personal",
                                existing=True, archives=["han/archive/2026-01-01-a"])
            self.assertEqual((code, r["status"]), (0, "ok"))
            text = self.text()
            self.assertIn(heading, text)
            self.assertIn("- `han/archive/2026-01-01-a`", text)
            self.assertNotIn("{{", text)
            self.assertNotIn("han:existing", text)
            _, rep = self.call("report")
            self.assertFalse(any("headings" in e for e in rep["gate"]["errors"]), rep["gate"]["errors"])

    def test_documents_live_under_docs_base_when_given(self):
        ws = self.tmp / "ws"
        ws.mkdir()
        code, r = self.call("scaffold", name="demo", language="en", lane="standard", kind="work", docs_base=str(ws))
        self.assertEqual((code, r["status"]), (0, "ok"))
        self.assertTrue((ws / "han" / "scope.md").is_file())
        self.assertFalse((self.proj / "han" / "scope.md").exists())
        _, rep = self.call("report", docs_base=str(ws))
        self.assertEqual(rep["stage"], "draft")

    def test_untouched_template_is_not_ready(self):
        self.call("scaffold", name="demo", language="en", lane="standard", kind="work")
        _, rep = self.call("report")
        self.assertFalse(rep["ready"])
        self.assertFalse(rep["gate"]["ok"])
        self.assertTrue(any("goal is empty" in e for e in rep["gate"]["errors"]))
        self.assertTrue(any("acceptance" in e for e in rep["gate"]["errors"]))
        self.assertEqual(rep["next"]["command"], "/han:idea")

    def test_refuses_unknown_lane_and_existing_file(self):
        code, r = self.call("scaffold", name="demo", language="en", lane="fast", kind="personal")
        self.assertEqual((code, r["status"]), (1, "fail"))
        self.call("scaffold", name="demo", language="en", lane="standard", kind="personal")
        code, r = self.call("scaffold", name="demo", language="en", lane="standard", kind="personal")
        self.assertEqual((code, r["status"]), (1, "fail"))


class Report(Base):
    def test_report_of_a_filled_scope(self):
        self.scope()
        code, rep = self.call("report")
        self.assertEqual((rep["stage"], rep["stages"], rep["lane"], rep["ready"]), ("draft", ["draft", "approved"], "standard", False))
        self.assertTrue(rep["gate"]["ok"])
        self.assertEqual(rep["requirements"], [{"id": "GOAL", "title": "Print a greeting from the command line.",
                                                "acceptance": [{"id": "A1", "text": 'running the tool prints "hello"'},
                                                               {"id": "A2", "text": 'running it with --name Ada prints "hello Ada"'}]}])
        self.assertEqual([(t["id"], t["parallel"], t["refs"], t["owns"], t["done"]) for t in rep["tasks"]],
                         [("T1", True, ["A1", "A2"], ["src/greet.py"], False), ("T2", False, ["A1"], [], False)])
        self.assertEqual((rep["docs"]["how"], rep["docs"]["all"]), ("han/scope.md", ["han/scope.md"]))
        self.assertEqual(rep["status_line"], "draft, 0/2 tasks done")

    def test_turkish_headings(self):
        self.scope(GOOD_EN.replace("## Goal", "## Amaç").replace("## Acceptance", "## Kabul")
                   .replace("## Tasks", "## Görevler").replace("## Notes", "## Notlar"))
        _, rep = self.call("report")
        self.assertTrue(rep["gate"]["ok"], rep["gate"])
        self.assertEqual(len(rep["requirements"][0]["acceptance"]), 2)

    def test_gate_errors(self):
        self.scope(GOOD_EN.replace("(A1, A2)", "").replace("(A1)", "(A9)"))
        _, rep = self.call("report")
        errs = " | ".join(rep["gate"]["errors"])
        self.assertIn("task T1 has no acceptance reference", errs)
        self.assertIn("T2 references unknown acceptance item A9", errs)

    def test_comments_do_not_count(self):
        self.scope(GOOD_EN.replace("## Tasks\n", "## Tasks\n<!-- - [ ] T9 example (A1) -->\n"))
        _, rep = self.call("report")
        self.assertEqual([t["id"] for t in rep["tasks"]], ["T1", "T2"])

    def test_duplicate_ids_and_missing_status(self):
        self.scope(GOOD_EN.replace("- A2:", "- A1:").replace("T2", "T1").replace("Status: draft", "Status: soon"))
        _, rep = self.call("report")
        errs = " | ".join(rep["gate"]["errors"])
        self.assertIn("duplicate acceptance id A1", errs)
        self.assertIn("duplicate task id T1", errs)
        self.assertIn("Status", errs)

    def test_headings_out_of_order(self):
        self.scope(GOOD_EN.replace("## Acceptance", "## Zzz").replace("## Tasks", "## Acceptance").replace("## Zzz", "## Tasks"))
        _, rep = self.call("report")
        self.assertTrue(any("out of order" in e for e in rep["gate"]["errors"]), rep["gate"]["errors"])

    def test_missing_headings(self):
        self.scope("# x\nStatus: draft\n\n## Goal\nsomething\n")
        _, rep = self.call("report")
        self.assertTrue(any("missing headings" in e for e in rep["gate"]["errors"]))


class Gate(Base):
    def test_approval_needs_the_user(self):
        self.scope()
        code, r = self.gate("approved")
        self.assertEqual((code, r["ok"], r["stage"]), (1, False, "draft"))
        self.assertEqual(r["errors"], [method.APPROVAL_ERROR])
        self.assertIn("Status: draft", self.text())
        code, r = self.gate("approved", True)
        self.assertEqual((code, r["ok"], r["stage"]), (0, True, "approved"))
        self.assertEqual(self.text().splitlines()[1], "Status: approved")
        _, rep = self.call("report")
        self.assertTrue(rep["ready"])
        self.assertEqual(rep["next"]["command"], "/han:build")

    def test_approval_refused_on_errors_even_when_approved(self):
        self.scope(GOOD_EN.replace("Print a greeting from the command line.", ""))
        code, r = self.gate("approved", True)
        self.assertEqual((code, r["stage"]), (1, "draft"))
        self.assertIn("Status: draft", self.text())

    def test_build_and_done(self):
        self.scope()
        self.assertEqual(self.gate("build")[0], 1)
        self.gate("approved", True)
        self.assertEqual(self.gate("build")[0], 0)
        code, r = self.gate("done")
        self.assertEqual(code, 1)
        self.assertIn("2 open task(s) in scope.md: T1, T2", r["errors"])
        self.call("update", actions=[{"type": "task_done", "id": "T1"}, {"type": "task_done", "id": "T2"}])
        self.assertEqual(self.gate("done")[0], 0)

    def test_reopening_needs_the_user(self):
        self.scope()
        self.gate("approved", True)
        code, r = self.gate("draft")
        self.assertEqual((code, r["stage"]), (0, "approved"))
        self.assertTrue(r["warnings"])
        code, r = self.gate("draft", True)
        self.assertEqual((r["stage"], self.text().splitlines()[1]), ("draft", "Status: draft"))

    def test_unknown_target(self):
        self.scope()
        code, r = self.gate("spec-approved")
        self.assertEqual(code, 1)
        self.assertIn("unknown target", r["errors"][0])


class Update(Base):
    def test_decisions_go_under_the_notes_heading(self):
        self.scope(GOOD_EN + "\n## Appendix\nextra\n")
        self.call("update", actions=[{"type": "decision", "text": "Use argparse"},
                                     {"type": "note", "doc": "han/scope.md", "text": "- a remark"}])
        text = self.text()
        self.assertLess(text.index("- 2026-01-02: Use argparse"), text.index("## Appendix"))
        self.assertLess(text.index("- a remark"), text.index("## Appendix"))
        self.assertGreater(text.index("- 2026-01-02: Use argparse"), text.index("## Notes"))

    def test_tasks_decisions_and_notes(self):
        self.scope()
        code, r = self.call("update", actions=[
            {"type": "task_done", "id": "T1"}, {"type": "decision", "text": "Use argparse\nstdlib is enough."},
            {"type": "note", "doc": "han/scope.md", "text": "- remember to tag the release"}])
        self.assertEqual((code, r["ok"], r["applied"]), (0, True, 3))
        text = self.text()
        self.assertIn("- [x] T1 [P]", text)
        self.assertIn("- 2026-01-02: Use argparse\n  stdlib is enough.", text)
        self.assertTrue(text.rstrip().endswith("- remember to tag the release"))
        self.call("update", actions=[{"type": "task_reopen", "id": "T1"}])
        self.assertIn("- [ ] T1 [P]", self.text())

    def test_errors_apply_nothing(self):
        self.scope()
        code, r = self.call("update", actions=[{"type": "task_done", "id": "T1"}, {"type": "task_done", "id": "T7"},
                                               {"type": "note", "doc": "han/other.md", "text": "x"}])
        self.assertEqual((code, r["ok"], r["applied"], len(r["errors"])), (1, False, 0, 2))
        self.assertIn("- [ ] T1", self.text())

    def test_task_id_prefix_is_exact(self):
        self.scope(GOOD_EN.replace("T2", "T10"))
        self.call("update", actions=[{"type": "task_done", "id": "T1"}])
        text = self.text()
        self.assertIn("- [x] T1 [P]", text)
        self.assertIn("- [ ] T10", text)


class Shipped(unittest.TestCase):
    def test_manifest_is_valid_for_han(self):
        m = json.loads((MODULE / "han-module.json").read_text())
        self.assertEqual(han.validate_manifest(m), [])
        self.assertEqual(han.guide_problems(m, MODULE), [])
        self.assertEqual(m["slots"][0]["guides"], {"idea": "${MODULE_ROOT}/guides/idea.md"})

    def test_templates_exist_in_both_languages(self):
        for lang in ("en", "tr"):
            self.assertTrue((MODULE / "templates" / lang / "scope.md").is_file())


if __name__ == "__main__":
    unittest.main()
