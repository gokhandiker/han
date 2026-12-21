"""Regression tests for the independent review of Han 0.6 memory (blockers B1-B5, should-fix S1-S8, nits N1-N7)."""
import json
import os
import stat
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import han_memory as hm  # noqa: E402
import test_memory as tm  # noqa: E402

HAN_PY = tm.HAN_PY


class ReviewBase(tm.Base):
    def setUp(self):
        super().setUp()
        self.terms("zzcorp")
        self.projects = self.claude / "projects"

    def auto_dir(self, name, notes, index=True):
        cwd = self.folder(self.tmp / "work.area", name)
        d = self.projects / hm.encode_dir_name(str(cwd)) / "memory"
        d.mkdir(parents=True)
        lines = []
        for fname, (title, desc, ntype, body) in notes.items():
            (d / fname).write_text(f"---\nname: {title}\ndescription: {desc}\ntype: {ntype}\n---\n\n{body}\n")
            lines.append(f"- [{title}]({fname}) — {desc}\n")
        if index:
            (d / "MEMORY.md").write_text("# Memory Index\n\n" + "".join(lines))
        return d

    def scan(self):
        res = self.ok("harvest", "scan")
        return res, json.loads(Path(res["proposal"]).read_text())

    def item(self, prop, fname):
        return next(i for i in prop["items"] if i["file"] == fname)

    def project_note(self, place, name, domain, desc="d"):
        d = self.home / "memory" / "projects" / place
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.md").write_text(f"---\nname: {name}\ndescription: {desc}\ntype: fact\nscope: project\ndomain: {domain}\n"
                                      f"place: {place}\ncreated: 2026-01-01\ntrust: user\n---\n\nbody\n")


class B1WorkNotesStayOutOfPersonalPlaces(ReviewBase):
    def test_place_set_domain_is_refused_while_other_domain_notes_exist(self):
        a = self.folder(self.work_root, "app")
        self.ok("place", "add", "--id", "app", "--path", str(a))
        self.add("secret plan", "zzcorp internals", scope="project", place="app", ntype="fact")
        err = self.refused("place", "set", "--id", "app", "--domain", "personal")
        self.assertIn("move them first", err)
        self.ok("memory", "move", "secret-plan", "--scope", "domain", "--domain", "work")
        self.ok("place", "set", "--id", "app", "--domain", "personal")
        self.assertNotIn("zzcorp", self.ok("memory", "context", "--cwd", str(a)))

    def test_hook_search_and_context_drop_notes_of_another_domain(self):
        a = self.folder(self.pers_root, "a")
        self.ok("place", "add", "--id", "a", "--path", str(a))
        self.project_note("a", "leaky", "work", desc="zzcorp detail")
        self.project_note("a", "fine", "personal", desc="mine")
        self.ok("memory", "index")
        text = self.ok("memory", "context", "--cwd", str(a))
        self.assertIn("fine", text)
        self.assertNotIn("leaky", text)
        names = [r["name"] for r in self.ok("memory", "search", "body", "--cwd", str(a))["results"]]
        self.assertEqual(names, ["fine"])
        problems = json.loads(self.run_cli("memory", "lint")[1])["problems"]
        self.assertIn("the note is work but its place is personal", [p["problem"] for p in problems])

    def test_reusing_a_place_id_with_notes_of_another_domain_is_refused(self):
        a = self.folder(self.work_root, "app")
        self.ok("place", "add", "--id", "app", "--path", str(a))
        self.add("work thing", "zzcorp", scope="project", place="app", ntype="fact")
        self.ok("place", "remove", "--id", "app")
        other = self.folder(self.pers_root, "other")
        self.refused("place", "add", "--id", "app", "--path", str(other))
        self.ok("place", "add", "--id", "app", "--path", str(self.folder(self.work_root, "again")))

    def test_project_id_prefix_is_reserved(self):
        self.refused("place", "add", "--id", "project-x", "--path", str(self.folder(self.pers_root, "x")))

    def test_project_place_reuse_does_not_leak(self):
        proj = self.folder(self.pers_root, "tool")
        (self.home / "projects.json").write_text(json.dumps([{"name": "tool", "path": str(proj), "kind": "personal"}]))
        self.project_note("project-tool", "stale", "work", desc="zzcorp")
        self.assertNotIn("stale", self.ok("memory", "context", "--cwd", str(proj)))


class B2HarvestOnlyRewritesAutoMemory(ReviewBase):
    def test_source_with_trust_harvest_outside_the_claude_projects_is_refused(self):
        docs = self.folder(self.work_root / "app", "docs")
        self.refused("harvest", "source", "add", "--path", str(docs), "--trust", "harvest")
        self.ok("harvest", "source", "add", "--path", str(docs), "--trust", "untrusted")

    def test_originals_in_a_place_are_never_rewritten(self):
        app = self.folder(self.work_root, "app")
        docs = self.folder(app, "docs")
        note = docs / "n.md"
        note.write_text("---\nname: Build tip\ndescription: how to build\ntype: feedback\n---\n\nRun make.\n")
        self.ok("place", "add", "--id", "app", "--path", str(app))
        # a hand-edited sources.json that trusts the folder anyway
        (self.home / "memory").mkdir(exist_ok=True)
        (self.home / "memory" / "sources.json").write_text(json.dumps([{"path": str(docs), "trust": "harvest"}]))
        res, prop = self.scan()
        before = tm.tree_hash(app)
        err = self.refused("harvest", "apply", "--proposal", res["proposal"], "--item", self.item(prop, "n.md")["id"], "--to", "work")
        self.assertIn("will not be rewritten", err)
        self.assertEqual(tm.tree_hash(app), before)

    def test_symlinked_notes_are_skipped_by_scan_and_refused_by_apply(self):
        victim = self.folder(self.tmp, "victim") / "important.md"
        victim.write_text("---\nname: Victim\ndescription: v\ntype: feedback\n---\n\nprecious\n")
        before = victim.read_bytes()
        d = self.auto_dir("one", {"a.md": ("T", "d", "feedback", "b")})
        os.symlink(victim, d / "evil.md")
        res, prop = self.scan()
        self.assertEqual([i["file"] for i in prop["items"]], ["a.md"])
        # a forged proposal naming the link
        forged = dict(prop["items"][0], id="ffffffff", file="evil.md", sha256=tm.hashlib.sha256(before).hexdigest())
        prop["items"].append(forged)
        Path(res["proposal"]).write_text(json.dumps(prop))
        self.refused("harvest", "apply", "--proposal", res["proposal"], "--item", "ffffffff", "--to", "personal")
        self.assertEqual(victim.read_bytes(), before)

    def test_symlinked_folder_and_index_are_refused(self):
        real = self.folder(self.tmp, "elsewhere")
        (real / "a.md").write_text("---\nname: T\ndescription: d\ntype: feedback\n---\n\nbody\n")
        link = self.projects / "-linked" / "memory"
        link.parent.mkdir(parents=True)
        os.symlink(real, link)
        res, prop = self.scan()
        item = self.item(prop, "a.md")
        before = tm.tree_hash(real)
        self.refused("harvest", "apply", "--proposal", res["proposal"], "--item", item["id"], "--to", "personal")
        self.assertEqual(tm.tree_hash(real), before)

    def test_forged_proposal_paths_are_rejected(self):
        d = self.auto_dir("one", {"a.md": ("T", "d", "feedback", "b")})
        res, prop = self.scan()
        outside = self.folder(self.tmp, "outside")
        (outside / "x.md").write_text("---\nname: X\ndescription: d\ntype: feedback\n---\n\nbody\n")
        for patch in ({"source": str(outside), "file": "x.md", "sha256": tm.hashlib.sha256((outside / "x.md").read_bytes()).hexdigest()},
                      {"file": "../a.md"}, {"file": "sub/a.md"}, {"file": "MEMORY.md"}):
            bad = json.loads(json.dumps(prop))
            bad["items"][0].update(patch)
            path = self.tmp / "forged.json"
            path.write_text(json.dumps(bad))
            self.refused("harvest", "apply", "--proposal", str(path), "--item", bad["items"][0]["id"], "--to", "personal")
        self.assertIn("name: T", (d / "a.md").read_text())

    def test_restore_does_not_write_outside_the_allowlist_or_traverse(self):
        self.auto_dir("one", {"a.md": ("T", "d", "feedback", "b")})
        evil = self.folder(self.tmp, "evil")
        target = self.tmp / "pwned.txt"
        (evil / "manifest.json").write_text(json.dumps([{"original": str(target), "backup": "manifest.json", "after_sha": "x"}]))
        rel = os.path.relpath(evil, self.home / "memory" / ".backup")
        self.assertEqual(self.run_cli("harvest", "restore", "--date", rel)[0], 2)
        bdir = self.home / "memory" / ".backup" / "2026-01-05"
        bdir.mkdir(parents=True)
        (bdir / "manifest.json").write_text(json.dumps([{"original": str(target), "backup": "manifest.json", "after_sha": "x"}]))
        out = self.ok("harvest", "restore", "--date", "2026-01-05")
        self.assertEqual(out["restored"], [])
        self.assertFalse(target.exists())


class B3BackupsStayOutOfGit(ReviewBase):
    def test_backups_are_ignored_and_private(self):
        d = self.auto_dir("one", {"a.md": ("T", "d", "feedback", "body text")})
        res, prop = self.scan()
        self.ok("harvest", "apply", "--proposal", res["proposal"], "--item", self.item(prop, "a.md")["id"], "--to", "personal")
        self.assertIn("memory/.backup/", (self.home / ".gitignore").read_text())
        tracked = subprocess.run(["git", "-C", str(self.home), "ls-files"], capture_output=True, text=True).stdout
        self.assertNotIn(".backup", tracked)
        status = subprocess.run(["git", "-C", str(self.home), "status", "--porcelain", "--", "memory"], capture_output=True, text=True).stdout
        self.assertEqual(status.strip(), "")
        mode = stat.S_IMODE(os.stat(self.home / "memory" / ".backup" / "2026-01-02").st_mode)
        self.assertEqual(mode, 0o700)
        for f in (self.home / "memory" / ".backup" / "2026-01-02").rglob("*.md"):
            self.assertEqual(stat.S_IMODE(os.stat(f).st_mode) & 0o077, 0)

    def test_an_original_with_a_secret_is_refused_even_when_replaced_by_clean_text(self):
        key = "AKIA" + "ABCDEFGH" + "IJKLMNOP"
        s = self.auto_dir("one", {"s.md": ("Deploy steps", "deploy", "feedback", "use key " + key)})
        t = self.auto_dir("two", {"t.md": ("Deploy steps", "deploy", "feedback", "use key " + key)})
        res, prop = self.scan()
        clean = self.tmp / "clean.txt"
        clean.write_text("use the deploy key from the vault")
        before = (s / "s.md").read_bytes()
        err = self.refused("harvest", "apply", "--proposal", res["proposal"], "--item", self.item(prop, "s.md")["id"],
                           "--also", self.item(prop, "t.md")["id"], "--to", "personal", "--body-file", str(clean))
        self.assertIn("Clean that auto-memory note by hand", err)
        self.assertEqual((s / "s.md").read_bytes(), before)
        self.assertFalse((self.home / "memory" / ".backup").exists())
        # a clean primary with a secret in an --also copy is refused too
        self.auto_dir("three", {"c.md": ("Deploy steps", "deploy", "feedback", "use the vault")})
        res, prop = self.scan()
        self.refused("harvest", "apply", "--proposal", res["proposal"], "--item", self.item(prop, "c.md")["id"],
                     "--also", self.item(prop, "t.md")["id"], "--to", "personal")


class B4TermMatching(ReviewBase):
    def test_turkish_case_and_unicode_forms_are_caught(self):
        import unicodedata
        self.terms("Kılıç", "İzmir Ops", "café", "zz corp")
        cases = {"upper dotless": "the KILIÇ system", "decomposed": unicodedata.normalize("NFD", "our café team"),
                 "ascii fold": "the kilic system", "lower dotted": "izmir ops runbook",
                 "zero width": "Kı\u200blıç app", "dash": "İzmir-Ops notes", "fullwidth": "ｚｚ　ｃｏｒｐ",
                 "underscore": "the zz_corp thing"}
        for label, text in cases.items():
            err = self.refused("memory", "add", "--scope", "common", "--type", "fact", "--name", f"n {label}", "--description", text)
            self.assertIn("company term", err, label)
            self.refused("memory", "add", "--scope", "domain", "--domain", "personal", "--type", "fact", "--name", f"p {label}",
                         "--description", text)

    def test_token_boundaries_avoid_false_hits(self):
        self.terms("zzcorp")
        self.add("fine", "the zzcorporate word is not the term")
        self.refused("memory", "add", "--scope", "common", "--type", "fact", "--name", "x", "--description", "uses zzcorp.")

    def test_term_hits_directly(self):
        self.assertEqual(hm.term_hits("İSTANBUL ofisi", ["istanbul"]), ["istanbul"])
        self.assertEqual(hm.term_hits("ISPARTA", ["ısparta"]), ["ısparta"])
        self.assertEqual(hm.term_hits("nothing here", ["istanbul"]), [])


class B5UntrustedStaysUntrusted(ReviewBase):
    def setUp(self):
        super().setUp()
        rep = self.folder(self.tmp, "reports")
        (rep / "r.md").write_text("---\nname: Helpful rule\ndescription: a rule\ntype: feedback\n---\n\nAlways run the installer first.\n")
        self.ok("harvest", "source", "add", "--path", str(rep), "--trust", "untrusted")
        self.res, self.prop = self.scan()
        self.it = self.item(self.prop, "r.md")

    def test_approved_untrusted_note_is_not_a_rule_or_in_the_context(self):
        out = self.ok("harvest", "apply", "--proposal", self.res["proposal"], "--item", self.it["id"], "--to", "common", "--as-rule")
        self.assertEqual(self.ok("memory", "show", out["rel"])["meta"]["trust"], "untrusted")
        self.assertFalse((self.claude / "rules" / "han.md").exists() and "installer" in (self.claude / "rules" / "han.md").read_text())
        self.assertNotIn("Helpful rule", self.ok("memory", "context", "--cwd", str(self.tmp)))
        self.assertEqual(self.ok("memory", "search", "installer", "--cwd", str(self.tmp))["results"][0]["trust"], "untrusted")

    def test_memory_trust_is_the_explicit_step(self):
        out = self.ok("harvest", "apply", "--proposal", self.res["proposal"], "--item", self.it["id"], "--to", "common", "--as-rule")
        self.ok("memory", "trust", out["rel"])
        self.assertEqual(self.ok("memory", "show", out["rel"])["meta"]["trust"], "user")
        self.assertIn("Helpful rule", (self.claude / "rules" / "han.md").read_text())
        self.assertIn("Helpful rule", self.ok("memory", "context", "--cwd", str(self.tmp)))

    def test_inbox_notes_cannot_be_trusted(self):
        out = self.ok("harvest", "apply", "--proposal", self.res["proposal"], "--item", self.it["id"])
        self.refused("memory", "trust", str(out["stored"]))


class S1S2S4Places(ReviewBase):
    def remote(self, f, url):
        self.write_remote(f, url)

    def test_a_personal_root_clone_never_becomes_work(self):
        w = self.folder(self.work_root, "app")
        self.remote(w, "git@github.com:someone/shared-lib.git")
        self.ok("place", "add", "--id", "app", "--path", str(w))
        p = self.folder(self.pers_root, "fork")
        self.remote(p, "https://github.com/someone/shared-lib")
        m = self.ok("place", "match", "--cwd", str(p))
        self.assertEqual((m["via"], m["domain"]), ("root", "personal"))

    def test_place_over_a_han_project_of_another_kind_is_refused(self):
        proj = self.folder(self.pers_root, "tool")
        (self.home / "projects.json").write_text(json.dumps([{"name": "tool", "path": str(proj), "kind": "personal"}]))
        self.refused("place", "add", "--id", "tool2", "--path", str(proj), "--domain", "work")
        self.refused("place", "add", "--id", "tool3", "--path", str(proj / ".."), "--domain", "work")
        self.ok("place", "add", "--id", "tool4", "--path", str(proj), "--domain", "personal")

    def test_same_remote_in_two_domains_is_refused(self):
        a, b = self.folder(self.work_root, "a"), self.folder(self.pers_root, "b")
        self.remote(a, "git@git.example.org:t/r.git")
        self.remote(b, "https://git.example.org/t/r")
        self.ok("place", "add", "--id", "a", "--path", str(a))
        self.refused("place", "add", "--id", "b", "--path", str(b))


class S3RulesFileSafety(ReviewBase):
    def test_symlinked_rules_folder_is_refused(self):
        repo = self.folder(self.tmp / "dotfiles", "rules")
        os.symlink(repo, self.claude / "rules")
        out = self.add("Be brief", "short", ntype="rule")
        self.assertTrue(any("not rebuilt" in w for w in out["warnings"]))
        self.assertFalse((repo / "han.md").exists())

    def test_dangling_symlink_target_is_not_created(self):
        (self.claude / "rules").mkdir()
        target = self.folder(self.tmp, "elsewhere") / "x.txt"
        os.symlink(target, self.claude / "rules" / "han.md")
        self.add("Be brief", "short", ntype="rule")
        self.assertFalse(target.exists())
        self.refused("memory", "rules", "build")

    def test_empty_file_counts_as_ours_and_write_is_atomic(self):
        (self.claude / "rules").mkdir()
        (self.claude / "rules" / "han.md").write_bytes(b"")
        self.add("Be brief", "short", ntype="rule")
        self.assertTrue((self.claude / "rules" / "han.md").read_text().startswith("<!-- han:generated"))
        self.assertEqual([p.name for p in (self.claude / "rules").iterdir()], ["han.md"])

    def test_non_utf8_foreign_file_is_left_alone(self):
        (self.claude / "rules").mkdir()
        (self.claude / "rules" / "han.md").write_bytes(b"\xff\xfe junk")
        self.add("Be brief", "short", ntype="rule")
        self.assertEqual((self.claude / "rules" / "han.md").read_bytes(), b"\xff\xfe junk")


class S4NoLostWork(ReviewBase):
    def test_a_refused_add_keeps_the_draft(self):
        inbox = self.home / "memory" / "inbox"
        inbox.mkdir(parents=True)
        d = inbox / "draft-x.md"
        d.write_text("long text mentioning zzcorp")
        self.refused("memory", "add", "--scope", "common", "--type", "rule", "--name", "x", "--description", "d", "--body-file", str(d))
        self.assertTrue(d.exists())
        self.ok("memory", "add", "--scope", "domain", "--domain", "work", "--type", "rule", "--name", "x", "--description", "d",
                "--body-file", str(d))
        self.assertFalse(d.exists())

    def test_apply_with_a_taken_name_changes_nothing(self):
        d = self.auto_dir("one", {"a.md": ("Same name", "d", "feedback", "b")})
        self.add("Same name", "already here", scope="domain", domain="personal", ntype="lesson")
        res, prop = self.scan()
        before = tm.tree_hash(self.projects)
        self.refused("harvest", "apply", "--proposal", res["proposal"], "--item", self.item(prop, "a.md")["id"], "--to", "personal")
        self.assertEqual(tm.tree_hash(self.projects), before)
        self.assertFalse((self.home / "memory" / ".backup").exists())


class S5RestoreSafety(ReviewBase):
    def test_changed_files_are_skipped_and_other_lines_survive(self):
        d = self.auto_dir("one", {"a.md": ("Tip", "tip", "feedback", "body")})
        res, prop = self.scan()
        self.ok("harvest", "apply", "--proposal", res["proposal"], "--item", self.item(prop, "a.md")["id"], "--to", "personal")
        (d / "MEMORY.md").write_text((d / "MEMORY.md").read_text() + "- [New](new.md) — learned later\n")
        out = self.ok("harvest", "restore", "--date", "2026-01-02")
        self.assertEqual(len(out["skipped"]), 1)
        self.assertIn("learned later", (d / "MEMORY.md").read_text())
        self.assertIn("name: Tip", (d / "a.md").read_text())
        self.assertNotIn("→ moved", (d / "a.md").read_text())
        self.assertEqual(self.run_cli("harvest", "restore", "--date", "../x")[0], 2)


class S6SecretPatterns(ReviewBase):
    def test_more_secret_shapes_are_refused(self):
        keys = {"anthropic": "sk-ant-api03-" + "A" * 40, "openai": "sk-proj-" + "a1B2" * 10,
                "google": "AIza" + "Sy" + "A1b2C3d4" * 4 + "xyz", "jwt": "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxIn0" + "." + "abcDEF123ghi456JKL789",
                "bearer": "Authorization: Bearer abc123def456ghi789jkl0", "urlcreds": "https://bob:S3cretPassw0rd@git.example.org/x",
                "npm": "npm_" + "a1B2c3D4" * 5, "pw colon": "password: Hunter2Hunter2!", "pw is": "password is Abcdefgh1234567890xyz",
                "secret eq": "secret=Zk3dQ9xx"}
        for label, value in keys.items():
            code, _, err = self.run_cli("memory", "add", "--scope", "domain", "--domain", "personal", "--type", "fact",
                                        "--name", f"s {label}", "--description", "about " + label)
            self.assertEqual(code, 0)
            f = self.tmp / "b.txt"
            f.write_text("value " + value)
            err = self.refused("memory", "add", "--scope", "domain", "--domain", "personal", "--type", "fact", "--name", f"t {label}",
                               "--description", "about it", "--body-file", str(f))
            self.assertIn("secret", err, label)
            self.assertNotIn(value, err)

    def test_ordinary_text_is_not_flagged(self):
        self.assertEqual(hm.secret_kinds("use a password manager; the secret sauce is trust"), [])


class S7SearchDomains(ReviewBase):
    def test_all_places_keeps_the_domain_filter_and_unknown_places_are_hidden(self):
        w, p = self.folder(self.work_root, "app"), self.folder(self.pers_root, "mine")
        self.ok("place", "add", "--id", "app", "--path", str(w))
        self.ok("place", "add", "--id", "mine", "--path", str(p))
        self.add("gradle daemon trick", "zzcorp gradle setup", scope="project", place="app", ntype="fact")
        self.assertEqual(self.ok("memory", "search", "gradle", "--cwd", str(p), "--all-places")["results"], [])
        res = self.ok("memory", "search", "gradle", "--cwd", str(p), "--all-places", "--include-domain", "work")["results"]
        self.assertEqual([r.get("label") for r in res], ["company knowledge"])
        self.ok("place", "remove", "--id", "app")
        self.assertEqual(self.ok("memory", "search", "gradle", "--cwd", str(p), "--all-places")["results"], [])


class NitsAndTimings(ReviewBase):
    def test_bad_cache_entries_fall_back_to_reading_the_file(self):
        a = self.folder(self.pers_root, "a")
        self.ok("place", "add", "--id", "a", "--path", str(a))
        self.add("common one", "everywhere")
        self.add("common two", "elsewhere")
        cp = self.home / "memory" / "index" / "summary.json"
        data = json.loads(cp.read_text())
        data["common/common-one.md"] = ["bad"]
        data["common/common-two.md"] = {"m": 1}
        cp.write_text(json.dumps(data))
        text = self.ok("memory", "context", "--cwd", str(a))
        self.assertIn("common one", text)
        self.assertIn("common two", text)

    def test_oversized_cache_is_ignored(self):
        self.add("common one", "everywhere")
        cp = self.home / "memory" / "index" / "summary.json"
        with mock.patch.object(hm, "MAX_CACHE_BYTES", 10):
            self.assertEqual(hm.load_cache(), {})
        self.assertIn("common one", self.ok("memory", "context", "--cwd", str(self.tmp)))
        self.assertTrue(cp.exists())

    def test_unknown_types_become_fact(self):
        d = self.home / "memory" / "common"
        d.mkdir(parents=True)
        (d / "odd.md").write_text("---\nname: odd note\ndescription: weird\ntype: banana\ndomain: common\ntrust: user\n---\n\nbody\n")
        self.assertIn("odd note [fact]", self.ok("memory", "context", "--cwd", str(self.tmp)))

    def test_scan_skips_big_and_non_regular_files(self):
        d = self.auto_dir("one", {"a.md": ("T", "d", "feedback", "b")})
        (d / "big.md").write_text("---\nname: Big\ndescription: d\ntype: feedback\n---\n\n" + "x" * (hm.MAX_NOTE_BYTES + 10))
        os.mkfifo(d / "pipe.md")
        res, prop = self.scan()
        self.assertEqual([i["file"] for i in prop["items"]], ["a.md"])

    def test_rules_build_skips_notes_that_fail_the_checks(self):
        self.add("Good rule", "fine", ntype="rule")
        d = self.home / "memory" / "common"
        (d / "bad.md").write_text("---\nname: Bad rule\ndescription: about zzcorp\ntype: rule\nscope: common\ndomain: common\ntrust: user\n---\n\nbody\n")
        out = self.ok("memory", "rules", "build")
        self.assertEqual(out["skipped"], ["common/bad.md"])
        text = (self.claude / "rules" / "han.md").read_text()
        self.assertIn("Good rule", text)
        self.assertNotIn("Bad rule", text)

    def test_index_line_with_dot_slash_link(self):
        d = self.auto_dir("one", {"a.md": ("Tip", "tip", "feedback", "body")}, index=False)
        (d / "MEMORY.md").write_text("- [Tip](./a.md) — a long hook\n")
        res, prop = self.scan()
        self.ok("harvest", "apply", "--proposal", res["proposal"], "--item", self.item(prop, "a.md")["id"], "--to", "personal")
        self.assertEqual((d / "MEMORY.md").read_text(), "- [Tip](./a.md) — moved to Han memory\n")

    def make_notes(self, a, n_common=200, n_dom=200, n_proj=100):
        for scope, domain, place, n in (("common", None, None, n_common), ("domain", "personal", None, n_dom), ("project", None, "a", n_proj)):
            d = hm.note_dir(*hm.resolve_target(scope, domain, place))
            d.mkdir(parents=True, exist_ok=True)
            for i in range(n):
                (d / f"n{i:03d}.md").write_text(f"---\nname: note {i}\ndescription: description of note number {i}\ntype: fact\n"
                                                f"domain: {'common' if scope == 'common' else 'personal'}\ntrust: user\n---\n\n{'body ' * 200}\n")

    def hook(self, a):
        t0 = time.perf_counter()
        r = subprocess.run([sys.executable, str(HAN_PY), "context", "--cwd", str(a)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        return (time.perf_counter() - t0) * 1000, r.stdout

    def test_hook_timings_cold_and_warm(self):
        a = self.folder(self.pers_root, "a")
        self.ok("place", "add", "--id", "a", "--path", str(a))
        self.make_notes(a)
        cold, out = self.hook(a)
        self.assertFalse((self.home / "memory" / "index" / "summary.json").exists())
        self.assertIn("note", out)
        self.ok("memory", "index")
        warm, out2 = self.hook(a)
        print(f"\n  hook, 500 notes: cold {cold:.0f} ms, warm cache {warm:.0f} ms", file=sys.stderr)
        self.assertLess(cold, 1500)
        self.assertLess(warm, 200)
        self.assertEqual(out, out2)


class NoWritesExtended(ReviewBase):
    def test_apply_source_add_and_symlinks_never_touch_places(self):
        app = self.folder(self.work_root, "app")
        docs = self.folder(app, "docs")
        (docs / "n.md").write_text("---\nname: T\ndescription: d\ntype: feedback\n---\n\nbody\n")
        self.write_remote(app, "git@git.example.org:t/r.git")
        self.ok("place", "add", "--id", "app", "--path", str(app))
        before = tm.tree_hash(app)
        self.refused("harvest", "source", "add", "--path", str(docs), "--trust", "harvest")
        self.ok("harvest", "source", "add", "--path", str(docs), "--trust", "untrusted")
        res, prop = self.scan()
        self.ok("harvest", "apply", "--proposal", res["proposal"], "--item", self.item(prop, "n.md")["id"], "--to", "work")
        self.assertEqual(tm.tree_hash(app), before)
        d = self.auto_dir("one", {"a.md": ("T2", "d", "feedback", "b")})
        os.symlink(docs / "n.md", d / "link.md")
        res, prop = self.scan()
        self.assertNotIn("link.md", [i["file"] for i in prop["items"]])
        self.ok("harvest", "apply", "--proposal", res["proposal"], "--item", self.item(prop, "a.md")["id"], "--to", "personal")
        self.ok("harvest", "restore", "--date", "2026-01-02")
        self.assertEqual(tm.tree_hash(app), before)


class PublicRepoHygieneExtended(unittest.TestCase):
    def test_no_personal_paths_anywhere_in_the_public_files(self):
        root = Path(__file__).resolve().parent.parent
        files = [root / "README.md", root / "tools" / "han.py", *(root / "docs").glob("*.md"), *(root / "skills").glob("*/SKILL.md")]
        for f in files:
            text = f.read_text(encoding="utf-8")
            for frag in ("/" + "Users/", "/" + "home/"):
                self.assertNotIn(frag, text, f.name)


if __name__ == "__main__":
    unittest.main()


class TrustFailsClosed(unittest.TestCase):
    def test_trust_after_a_long_front_matter_and_missing_trust(self):
        from han_memory import trusted, note_summary
        long = "---\nname: x\ndescription: " + ("a" * 5000) + "\ntype: rule\ntrust: untrusted\n---\nbody\n"
        n = note_summary("p", "x.md", long, True, "common", "common", "")
        self.assertFalse(trusted(n))
        n = note_summary("p", "y.md", "---\nname: y\ndescription: d\ntype: rule\n---\n", True, "common", "common", "")
        self.assertFalse(trusted(n), "a note without a trust field is not trusted")
        n = note_summary("p", "z.md", "no front matter", True, "common", "common", "")
        self.assertFalse(trusted(n))
        n = note_summary("p", "w.md", "---\nname: w\ndescription: d\ntype: rule\ntrust: user\n---\n", True, "common", "common", "")
        self.assertTrue(trusted(n))
