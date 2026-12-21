#!/usr/bin/env python3
"""Han built-in `quick` method module (define slot).

One file, `han/scope.md`: a goal, acceptance items (`- A1: ...`), tasks (`- [ ] T1 [P] text (A1)`) and notes.
Stages `draft -> approved`; approval needs the user. Talks to Han only through the define contract (docs/define.md):
`method.py {scaffold|report|gate|update} --project P --input in.json --output out.json`. Works standalone; imports
nothing from Han.
"""
import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path

MODULE_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = MODULE_ROOT / "templates"
METHOD = "quick"
LANGS = ("en", "tr")
LANES = ("standard",)
STAGES = ["draft", "approved"]
SCOPE = "han/scope.md"
APPROVAL_ERROR = "approval by the user is required (approved_by_user: true)"

HEADINGS = {"en": ["Goal", "Acceptance", "Tasks", "Notes"], "tr": ["Amaç", "Kabul", "Görevler", "Notlar"]}
STATUS_RE = re.compile(r"^Status:\s*(draft|approved)\s*$")
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
ACCEPT_RE = re.compile(r"^-\s+(A\d+)\s*:\s*(.*\S)\s*$")
TASK_RE = re.compile(r"^- \[( |x)\] T(\d+):?( \[P\])? (.*)$")
TASK_LIKE_RE = re.compile(r"^- \[[ xX]\] T")
TASK_REFS_RE = re.compile(r"\((A\d+(?:\s*,\s*A\d+)*)\)\s*$")
BACKTICK_RE = re.compile(r"`([^`\s]+)`")
PATH_LIKE_RE = re.compile(r"^[\w.@+\-/]+$")


class Refuse(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def today():
    value = os.environ.get("HAN_TODAY")
    if value:
        datetime.date.fromisoformat(value)
        return value
    return datetime.date.today().isoformat()


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return None


def status_of(text):
    lines = text.splitlines()
    m = STATUS_RE.match(lines[1]) if len(lines) > 1 else None
    return m.group(1) if m else None


def sections(text):
    """{canonical English heading: [lines]} for `## ` sections of the comment-free text (either language)."""
    canon = {h: HEADINGS["en"][i] for lang in LANGS for i, h in enumerate(HEADINGS[lang])}
    res, cur = {}, None
    for line in COMMENT_RE.sub("", text).splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m and not line.startswith("###"):
            cur = canon.get(m.group(1))
            if cur is not None:
                res.setdefault(cur, [])
        elif cur is not None:
            res[cur].append(line)
    return res


def in_order(required, found):
    """True when `required` appears in `found` in this order (other headings may sit between)."""
    it = iter(found)
    return all(any(h == f for f in it) for h in required)


def append_to_notes(text, addition):
    """Add `addition` (lines) at the end of the Notes section; at the end of the file when there is no Notes heading."""
    lines = text.splitlines()
    notes = {HEADINGS[lang][3] for lang in LANGS}
    start = next((i for i, l in enumerate(lines) if re.match(r"^##\s+(.+?)\s*$", l) and not l.startswith("###")
                  and l[2:].strip() in notes), None)
    if start is None:
        return text.rstrip("\n") + "\n" + addition + "\n"
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"^##\s", lines[i]) and not lines[i].startswith("###")),
               len(lines))
    last = max([i for i in range(start, end) if lines[i].strip()] or [start])
    lines[last + 1:last + 1] = addition.splitlines()
    return "\n".join(lines) + "\n"


def parse(text):
    """-> (goal, acceptance [(id, text)], tasks, errors, warnings)"""
    errors, warnings = [], []
    secs = sections(text)
    heading_lines = [m.group(1) for m in re.finditer(r"^##\s+(.+?)\s*$", COMMENT_RE.sub("", text), re.M)]
    if not any(in_order(HEADINGS[lang], heading_lines) for lang in LANGS):
        errors.append("scope.md: missing headings or out of order (expected Goal, Acceptance, Tasks, Notes in this order)")
    goal = "\n".join(l.strip() for l in secs.get("Goal", []) if l.strip()).strip()
    acceptance, seen = [], set()
    for line in secs.get("Acceptance", []):
        m = ACCEPT_RE.match(line.strip())
        if m:
            if m.group(1) in seen:
                errors.append(f"scope.md: duplicate acceptance id {m.group(1)}")
            seen.add(m.group(1))
            acceptance.append((m.group(1), m.group(2)))
    tasks, tids = [], set()
    for line in secs.get("Tasks", []):
        m = TASK_RE.match(line)
        if m:
            body = m.group(4)
            refs = TASK_REFS_RE.search(body)
            ids = [r.strip() for r in refs.group(1).split(",")] if refs else []
            if refs:
                body = body[:refs.start()].rstrip()
            owns = [p for p in BACKTICK_RE.findall(body) if PATH_LIKE_RE.match(p) and ("/" in p or "." in p)]
            t = {"id": "T" + m.group(2), "text": body, "parallel": bool(m.group(3)), "refs": ids,
                 "done": m.group(1) == "x", "owns": list(dict.fromkeys(owns))}
            if t["id"] in tids:
                errors.append(f"scope.md: duplicate task id {t['id']}")
                continue
            tids.add(t["id"])
            tasks.append(t)
        elif TASK_LIKE_RE.match(line):
            warnings.append("scope.md: a line looks like a task but does not parse (expected '- [ ] T<n> text (A1)')")
    return goal, acceptance, tasks, errors, warnings


def structural(text):
    """Checks every stage shares. -> (goal, acceptance, tasks, errors, warnings)"""
    goal, acceptance, tasks, errors, warnings = parse(text)
    if status_of(text) is None:
        errors.append("scope.md: line 2 must be 'Status: draft' or 'Status: approved'")
    if not goal:
        errors.append("scope.md: the goal is empty")
    if not acceptance:
        errors.append("scope.md: needs at least one acceptance item ('- A1: ...')")
    if not tasks:
        errors.append("scope.md: needs at least one task")
    ids = {a for a, _ in acceptance}
    for t in tasks:
        if not t["refs"]:
            errors.append(f"scope.md: task {t['id']} has no acceptance reference (A1, ...)")
        for r in t["refs"]:
            if r not in ids:
                errors.append(f"scope.md: task {t['id']} references unknown acceptance item {r}")
    return goal, acceptance, tasks, list(dict.fromkeys(errors)), warnings


def set_status(path, value):
    text = read_text(path)
    if text is None:
        return
    lines = text.splitlines(keepends=True)
    if len(lines) > 1 and STATUS_RE.match(lines[1].rstrip("\n")):
        lines[1] = f"Status: {value}\n"
        Path(path).write_text("".join(lines), encoding="utf-8")


EXISTING_RE = re.compile(r"<!-- han:existing -->\n(.*?)<!-- /han:existing -->\n", re.S)


def do_scaffold(project, inp):
    lane = inp["lane"]
    if lane not in LANES:
        raise Refuse(f"lane must be one of {', '.join(LANES)}")
    src = TEMPLATES_DIR / inp["language"] / "scope.md"
    if not src.is_file():
        raise Refuse(f"missing template: {src}", 3)
    dest = Path(project) / SCOPE
    if dest.exists():
        raise Refuse(f"already exists: {SCOPE}")
    existing = inp.get("existing") is True
    text = EXISTING_RE.sub(lambda m: m.group(1) if existing else "", src.read_text(encoding="utf-8"))
    archives = [a for a in inp.get("archives") or [] if isinstance(a, str)]
    values = {"name": inp["name"], "date": today(), "kind": inp["kind"],
              "archives": "\n".join(f"- `{a}`" for a in archives)}
    for k, v in values.items():
        text = text.replace("{{" + k + "}}", v)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
    return {"contract": "define-scaffold-result/v1", "status": "ok", "files": [SCOPE], "stage": "draft", "lane": lane,
            "summary": f"Wrote {SCOPE} ({inp['language']})."}


def stage_of(text):
    return "approved" if text is not None and status_of(text) == "approved" else "draft"


def do_report(project):
    text = read_text(Path(project) / SCOPE)
    if text is None:
        raise Refuse(f"{SCOPE} not found")
    stage = stage_of(text)
    goal, acceptance, tasks, errors, warnings = structural(text)
    open_n = sum(1 for t in tasks if not t["done"])
    title = (goal.splitlines()[0][:80] if goal else "Goal")
    requirements = [{"id": "GOAL", "title": title,
                     "acceptance": [{"id": a, "text": t} for a, t in acceptance]}] if acceptance else []
    ready = stage == "approved" and not errors and bool(requirements) and bool(tasks)
    nxt = {"text": "Run /han:build", "command": "/han:build"}
    if stage == "draft":
        nxt = {"text": "Run /han:idea to finish and approve the scope", "command": "/han:idea"}
    status = stage
    if tasks:
        status += f", {len(tasks) - open_n}/{len(tasks)} tasks done"
    return {"contract": "define-report/v1", "method": METHOD, "stage": stage, "stages": STAGES, "lane": "standard",
            "ready": ready,
            "gate": {"ok": not errors, "errors": errors, "warnings": warnings, "open_items": open_n},
            "requirements": requirements, "tasks": tasks,
            "docs": {"how": SCOPE, "decisions": SCOPE, "all": [SCOPE]},
            "next": nxt, "status_line": status}


def do_gate(project, inp):
    path = Path(project) / SCOPE
    text = read_text(path)
    to, approved = inp["to"], inp["approved_by_user"]
    errors, warnings = [], []
    if text is None:
        errors.append(f"{SCOPE} not found")
        return {"contract": "define-gate-result/v1", "ok": False, "errors": errors, "warnings": warnings, "stage": "draft"}
    cur = stage_of(text)
    if to in ("approved", "build", "done"):
        _, _, tasks, errors, warnings = structural(text)
        if to in ("build", "done") and status_of(text) != "approved" and not errors:
            errors.append("scope.md: Status must be approved")
        if to == "done":
            left = [t["id"] for t in tasks if not t["done"]]
            if left:
                errors.append(f"{len(left)} open task(s) in scope.md: {', '.join(left)}")
        if to == "approved" and not errors and cur == "draft":
            if not approved:
                errors.append(APPROVAL_ERROR)
            else:
                set_status(path, "approved")
    elif to == "draft":
        if cur == "approved":
            if approved:
                set_status(path, "draft")
            else:
                warnings.append("stage stays approved: reopening needs approved_by_user: true")
    else:
        errors.append(f"unknown target {to!r}; stages: {', '.join(STAGES)}, build, done")
    return {"contract": "define-gate-result/v1", "ok": not errors, "errors": errors, "warnings": warnings,
            "stage": stage_of(read_text(path))}


def do_update(project, inp):
    path = Path(project) / SCOPE
    text = read_text(path)
    if text is None:
        return {"contract": "define-update-result/v1", "ok": False, "applied": 0, "errors": [f"{SCOPE} not found"]}
    errors, applied = [], 0
    for i, a in enumerate(inp["actions"]):
        t = a["type"]
        if t in ("task_done", "task_reopen"):
            want = "x" if t == "task_done" else " "
            pat = re.compile(r"^(- \[)[ x](\] " + re.escape(a["id"]) + r"(?![0-9])(?::?\s|:|$))", re.M)
            if not pat.search(text):
                errors.append(f"actions[{i}]: task {a['id']} not found in scope.md")
                continue
            text = pat.sub(lambda m: m.group(1) + want + m.group(2), text, count=1)
        elif t == "decision":
            first, _, rest = a["text"].strip().partition("\n")
            line = f"- {today()}: {first.strip()}"
            if rest.strip():
                line += "".join("\n  " + l.strip() for l in rest.strip().splitlines())
            text = append_to_notes(text, line)
        else:
            if a["doc"] != SCOPE:
                errors.append(f"actions[{i}]: doc {a['doc']!r} is not {SCOPE}")
                continue
            text = append_to_notes(text, a["text"].strip())
        applied += 1
    if errors:
        return {"contract": "define-update-result/v1", "ok": False, "applied": 0, "errors": errors}
    path.write_text(text, encoding="utf-8")
    return {"contract": "define-update-result/v1", "ok": True, "applied": applied, "errors": []}


INPUT_CONTRACTS = {"scaffold": "define-scaffold/v1", "report": "define-report-request/v1", "gate": "define-gate/v1",
                   "update": "define-update/v1"}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="method.py")
    ap.add_argument("action", choices=sorted(INPUT_CONTRACTS))
    ap.add_argument("--project", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args(argv)
    try:
        inp = json.loads(Path(args.input).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"method.py: cannot read input: {e}", file=sys.stderr)
        return 2
    if not isinstance(inp, dict) or inp.get("contract") != INPUT_CONTRACTS[args.action]:
        print(f"method.py: input must be a {INPUT_CONTRACTS[args.action]} object", file=sys.stderr)
        return 2
    # The documents live under `docs_base` (an outside workspace) when the request names one, else in the project.
    project = Path(inp.get("docs_base") or args.project)
    if not project.is_dir():
        print(f"method.py: project {project} is not a folder", file=sys.stderr)
        return 2
    code = 0
    try:
        if args.action == "scaffold":
            result = do_scaffold(project, inp)
        elif args.action == "report":
            result = do_report(project)
        elif args.action == "gate":
            result = do_gate(project, inp)
            code = 0 if result["ok"] else 1
        else:
            result = do_update(project, inp)
            code = 0 if result["ok"] else 1
    except Refuse as e:
        if args.action != "scaffold":
            print(f"method.py: {e}", file=sys.stderr)
            return e.code
        result = {"contract": "define-scaffold-result/v1", "status": "fail", "files": [], "stage": "draft",
                  "lane": inp.get("lane", ""), "summary": str(e)}
        code = e.code
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
