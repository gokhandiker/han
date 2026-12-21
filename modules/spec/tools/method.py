#!/usr/bin/env python3
"""Han built-in `spec` method module (define slot).

The original spec-driven method: brief -> spec -> plan -> tasks under `han/`, with `Status:`/`Decision:` lines,
`### R<n>` requirements with WHEN/THEN scenarios, `- [ ] T<n> [P] text (R1)` tasks and a fast lane (brief + tasks).
Talks to Han only through the define contract (docs/define.md): `method.py {scaffold|report|gate|update}
--project P --input in.json --output out.json`. Works standalone; imports nothing from Han.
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
METHOD = "spec"
LANGS = ("en", "tr")
LANES = ("standard", "fast")
LANE_ALIASES = {"full": "standard"}
STAGES = {"standard": ["idea", "brief-approved", "spec-approved"], "fast": ["idea", "brief-approved"]}
STAGE_ALIASES = {"brief": "brief-approved", "spec": "spec-approved"}
DOCS_DIR = "han"
STATE_FILE = "method.json"
DOC_FILES = {"standard": ["brief.md", "spec.md", "plan.md", "tasks.md", "decisions.md"],
             "fast": ["brief.md", "tasks.md", "decisions.md"]}
APPROVAL_ERROR = "approval by the user is required (approved_by_user: true)"

HEADINGS = {
    "brief": {
        "en": ["Problem", "Users", "Success signal", "Non-goals", "Risks and assumptions", "Alternatives", "Decision"],
        "tr": ["Sorun", "Kullanıcılar", "Başarı işareti", "Kapsam dışı", "Riskler ve varsayımlar", "Alternatifler", "Karar"],
    },
    "spec": {
        "en": ["Overview", "Requirements", "Non-functional", "Open questions"],
        "tr": ["Genel bakış", "Gereksinimler", "İşlevsel olmayan", "Açık sorular"],
    },
    "plan": {
        "en": ["Approach", "Components", "Decisions", "Testing", "Risks"],
        "tr": ["Yaklaşım", "Bileşenler", "Kararlar", "Test", "Riskler"],
    },
    "tasks": {"en": ["Tasks"], "tr": ["Görevler"]},
}
REQUIREMENTS_HEADING = {"en": "Requirements", "tr": "Gereksinimler"}
SUCCESS_HEADING = {"en": "Success signal", "tr": "Başarı işareti"}

TASK_RE = re.compile(r"^- \[( |x)\] T(\d+):?( \[P\])? (.*)$")
TASK_LIKE_RE = re.compile(r"^- \[[ xX]\] T")
TASK_REFS_RE = re.compile(r"\((R\d+(?:\s*,\s*R\d+)*)\)\s*$")
REQ_RE = re.compile(r"^###\s+R(\d+)\b")
SCENARIO_RE = re.compile(r"^\s*- WHEN\b.*\bTHEN\b")
STATUS_RE = re.compile(r"^Status:\s*(draft|approved)\s*$")
DECISION_RE = re.compile(r"^Decision:\s*(go|park|drop)\s*$", re.M)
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


# ---- state and documents ----

def docs_dir(project):
    return Path(project) / DOCS_DIR


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return None


def state_of(project):
    """Lane and language of the project. Stored in han/method.json; projects from before it existed fall back to
    what the documents show (no spec.md: fast lane; Turkish headings: tr)."""
    d = docs_dir(project)
    data = {}
    try:
        data = json.loads((d / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    if not isinstance(data, dict):
        data = {}
    lane = LANE_ALIASES.get(data.get("lane"), data.get("lane"))
    if lane not in LANES:
        lane = "standard" if (d / "spec.md").is_file() else "fast"
    lang = data.get("language")
    if lang not in LANGS:
        brief = read_text(d / "brief.md") or ""
        lang = "tr" if re.search(r"^##\s+Sorun\s*$", brief, re.M) else "en"
    return lane, lang


def split_headings(text):
    """Return [(heading, [lines])] for `## ` sections, ignoring code fences."""
    sections, cur, fence = [], None, False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        m = None if fence else re.match(r"^##\s+(.+?)\s*$", line)
        if m and not line.startswith("###"):
            cur = (m.group(1), [])
            sections.append(cur)
        elif cur is not None:
            cur[1].append(line)
    return sections


def check_headings(label, text, required, errors):
    found = [h for h, _ in split_headings(text)]
    pos = 0
    for req in required:
        if req not in found:
            errors.append(f"{label}: missing heading '## {req}'")
        elif req not in found[pos:]:
            errors.append(f"{label}: heading '## {req}' is out of order")
        else:
            pos = found.index(req, pos) + 1


def read_doc(project, fname, errors):
    text = read_text(docs_dir(project) / fname)
    if text is None:
        errors.append(f"{fname}: file not found")
    return text


def status_of(text):
    lines = text.splitlines()
    m = STATUS_RE.match(lines[1]) if len(lines) > 1 else None
    return m.group(1) if m else None


def decision_of(text):
    m = DECISION_RE.search(text)
    return m.group(1) if m else None


def check_doc(project, fname, kind, lang, errors):
    text = read_doc(project, fname, errors)
    if text is None:
        return None
    check_headings(fname, text, HEADINGS[kind][lang], errors)
    if status_of(text) is None:
        errors.append(f"{fname}: line 2 must be 'Status: draft' or 'Status: approved'")
    return text


def parse_tasks(text):
    tasks = []
    for line in text.splitlines():
        m = TASK_RE.match(line)
        if m:
            body = m.group(4)
            refs = TASK_REFS_RE.search(body)
            ids = [r.strip() for r in refs.group(1).split(",")] if refs else []
            if refs:
                body = body[:refs.start()].rstrip()
            owns = [p for p in BACKTICK_RE.findall(body) if PATH_LIKE_RE.match(p) and ("/" in p or "." in p)]
            tasks.append({"id": "T" + m.group(2), "text": body, "parallel": bool(m.group(3)), "refs": ids,
                          "done": m.group(1) == "x", "owns": list(dict.fromkeys(owns))})
    return tasks


def check_tasks(text, errors, warnings):
    """Parse tasks; report malformed task lines (warning) and duplicate ids (error)."""
    tasks = parse_tasks(text)
    seen = set()
    for t in tasks:
        if t["id"] in seen:
            errors.append(f"tasks.md: duplicate task id {t['id']}")
        seen.add(t["id"])
    for i, line in enumerate(text.splitlines(), 1):
        if TASK_LIKE_RE.match(line) and not TASK_RE.match(line):
            warnings.append(f"tasks.md:{i}: line looks like a task but does not parse (expected '- [ ] T<n> text')")
    return tasks


def parse_requirements(text, lang, errors):
    """{id: {"title", "scenarios": [text, ...]}} in file order; duplicate ids are errors."""
    reqs = {}
    for heading, lines in split_headings(text):
        if heading != REQUIREMENTS_HEADING[lang]:
            continue
        cur = None
        for line in lines:
            m = REQ_RE.match(line)
            if m:
                rid = "R" + m.group(1)
                if rid in reqs:
                    errors.append(f"spec.md: duplicate requirement id {rid}")
                    cur = None
                else:
                    title = re.sub(r"^###\s+R\d+\s*[:\-—]?\s*", "", line).strip()
                    cur = reqs[rid] = {"title": title, "scenarios": []}
            elif line.startswith("### ") or line.startswith("## "):
                cur = None
            elif cur is not None and SCENARIO_RE.match(line):
                cur["scenarios"].append(line.strip()[2:].strip())
    return reqs


def success_signals(brief, lang):
    """Fast lane: the lines under the brief's success-signal heading are the acceptance items."""
    items = []
    for heading, lines in split_headings(brief or ""):
        if heading != SUCCESS_HEADING[lang]:
            continue
        in_comment = False
        for line in lines:
            s = line.strip()
            if in_comment:
                in_comment = "-->" not in s
                continue
            if s.startswith("<!--"):
                in_comment = "-->" not in s
                continue
            if s:
                items.append(re.sub(r"^[-*]\s+", "", s))
    return items


# ---- checks ----

def check_brief(project, lang, errors, approved):
    text = check_doc(project, "brief.md", "brief", lang, errors)
    if text is None:
        return
    decision = decision_of(text)
    if decision is None:
        errors.append("brief.md: missing 'Decision: go|park|drop' line")
    if approved:
        if status_of(text) != "approved":
            errors.append("brief.md: Status must be approved")
        if decision is not None and decision != "go":
            errors.append(f"brief.md: Decision is {decision}, must be go")


def check_spec_stage(project, lang, errors, warnings):
    check_brief(project, lang, errors, approved=True)
    spec = check_doc(project, "spec.md", "spec", lang, errors)
    check_doc(project, "plan.md", "plan", lang, errors)
    tasks_text = check_doc(project, "tasks.md", "tasks", lang, errors)
    reqs = parse_requirements(spec, lang, errors) if spec else {}
    for rid, r in reqs.items():
        if not r["scenarios"]:
            errors.append(f"spec.md: requirement {rid} has no '- WHEN … THEN …' scenario")
    if spec and not reqs:
        errors.append("spec.md: no requirements (add at least one '### R<n>' under Requirements)")
    if tasks_text is not None:
        tasks = check_tasks(tasks_text, errors, warnings)
        if not tasks:
            errors.append("tasks.md: needs at least one task")
        referenced = set()
        for t in tasks:
            for ref in t["refs"]:
                referenced.add(ref)
                if spec and ref not in reqs:
                    errors.append(f"tasks.md: {t['id']} references unknown requirement {ref}")
        if spec:
            for rid in reqs:
                if rid not in referenced:
                    warnings.append(f"requirement {rid} is not referenced by any task")


def question_lines(project):
    found = []
    for fname in ("spec.md", "plan.md"):
        text = read_text(docs_dir(project) / fname)
        if text is None:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if "[QUESTION]" in line:
                found.append(f"{fname}:{i}: unresolved [QUESTION]")
    return found


def check_stage_level(project, lane, lang, level):
    """Structural checks for a define stage, without the user-approval requirement. -> (errors, warnings)"""
    errors, warnings = [], []
    if level == "brief-approved":
        check_brief(project, lang, errors, approved=False)
        text = read_text(docs_dir(project) / "brief.md")
        if text is not None and decision_of(text) not in (None, "go"):
            errors.append(f"brief.md: Decision is {decision_of(text)}, must be go")
    elif level == "spec-approved":
        check_spec_stage(project, lang, errors, warnings)
        errors.extend(question_lines(project))
    return list(dict.fromkeys(errors)), warnings


def check_build_level(project, lane, lang, pending=False):
    """Original `build` check. `pending` is for approving the last stage itself: Status is not yet approved. -> (errors, warnings)"""
    errors, warnings = [], []
    if lane == "standard":
        check_spec_stage(project, lang, errors, warnings)
        for fname in ("spec.md", "plan.md"):
            text = read_text(docs_dir(project) / fname)
            if text is not None and status_of(text) != "approved":
                errors.append(f"{fname}: Status must be approved")
        errors.extend(question_lines(project))
    else:
        check_brief(project, lang, errors, approved=not pending)
        text = check_doc(project, "tasks.md", "tasks", lang, errors)
        if text is not None and not check_tasks(text, errors, warnings):
            errors.append("tasks.md: needs at least one task")
        brief = read_text(docs_dir(project) / "brief.md")
        if brief is not None and not success_signals(brief, lang):
            errors.append("brief.md: the success signal is empty (the fast lane takes its acceptance items from it)")
    return list(dict.fromkeys(errors)), warnings


def tasks_of(project):
    text = read_text(docs_dir(project) / "tasks.md")
    return parse_tasks(text) if text is not None else []


def derive_stage(project, lane):
    d = docs_dir(project)
    brief = read_text(d / "brief.md")
    if brief is None or status_of(brief) != "approved" or decision_of(brief) != "go":
        return "idea"
    if lane == "fast":
        return "brief-approved"
    for fname in ("spec.md", "plan.md"):
        text = read_text(d / fname)
        if text is None or status_of(text) != "approved":
            return "brief-approved"
    return "spec-approved"


# ---- scaffold ----

EXISTING_RE = re.compile(r"<!-- han:existing -->\n(.*?)<!-- /han:existing -->\n", re.S)


def apply_existing(text, existing):
    """Templates mark an optional block (the current state of an existing project): keep it when `existing`."""
    return EXISTING_RE.sub(lambda m: m.group(1) if existing else "", text)


def do_scaffold(project, inp):
    lane = LANE_ALIASES.get(inp["lane"], inp["lane"])
    if lane not in LANES:
        raise Refuse(f"lane must be one of {', '.join(LANES)}")
    lang = inp["language"]
    tdir = TEMPLATES_DIR / lang
    names = DOC_FILES[lane]
    missing = [str(tdir / f) for f in names if not (tdir / f).is_file()]
    if missing:
        raise Refuse("missing templates: " + ", ".join(missing), 3)
    d = docs_dir(project)
    existing = inp.get("existing") is True
    # A new cycle in the same project keeps the project-level decisions document.
    keep = [f for f in names if f == "decisions.md" and existing and (d / f).is_file()]
    clash = [f for f in names if (d / f).exists() and f not in keep]
    if clash:
        raise Refuse("already exists: " + ", ".join(f"{DOCS_DIR}/{f}" for f in clash))
    archives = [a for a in inp.get("archives") or [] if isinstance(a, str)]
    values = {"name": inp["name"], "date": today(), "kind": inp["kind"],
              "archives": "\n".join(f"- `{a}`" for a in archives)}
    d.mkdir(parents=True, exist_ok=True)
    files = []
    for f in names:
        files.append(f"{DOCS_DIR}/{f}")
        if f in keep:
            continue
        text = apply_existing((tdir / f).read_text(encoding="utf-8"), existing)
        for k, v in values.items():
            text = text.replace("{{" + k + "}}", v)
        (d / f).write_text(text, encoding="utf-8")
    (d / STATE_FILE).write_text(json.dumps({"method": METHOD, "lane": lane, "language": lang}, indent=2) + "\n", encoding="utf-8")
    files.append(f"{DOCS_DIR}/{STATE_FILE}")
    return {"contract": "define-scaffold-result/v1", "status": "ok", "files": files, "stage": "idea", "lane": lane,
            "summary": f"Wrote {len(names)} documents ({lane} lane, {lang})."}


# ---- report ----

def build_requirements(project, lane, lang):
    d = docs_dir(project)
    if lane == "standard":
        spec = read_text(d / "spec.md")
        reqs = parse_requirements(spec, lang, []) if spec else {}
        return [{"id": rid, "title": r["title"],
                 "acceptance": [{"id": f"{rid}.{k}", "text": s} for k, s in enumerate(r["scenarios"], 1)]}
                for rid, r in reqs.items() if r["scenarios"]]
    items = success_signals(read_text(d / "brief.md"), lang)
    if not items:
        return []
    return [{"id": "R1", "title": SUCCESS_HEADING[lang], "acceptance": [{"id": f"R1.{k}", "text": s}
                                                                      for k, s in enumerate(items, 1)]}]


def do_report(project):
    lane, lang = state_of(project)
    stages = STAGES[lane]
    stage = derive_stage(project, lane)
    ci = stages.index(stage)
    last = ci == len(stages) - 1
    if last:
        errors, warnings = check_build_level(project, lane, lang)
    else:
        errors, warnings = check_stage_level(project, lane, lang, stages[ci + 1])
    tasks = tasks_of(project)
    open_n = sum(1 for t in tasks if not t["done"])
    requirements = build_requirements(project, lane, lang)
    ready = last and not errors and bool(requirements)
    nxt = {"text": "Run /han:build", "command": "/han:build"}
    if stage == "idea":
        nxt = {"text": "Run /han:idea to finish and approve the brief", "command": "/han:idea"}
    elif not last:
        nxt = {"text": "Run /han:spec to write and approve the spec, plan and tasks", "command": "/han:spec"}
    status = stage.replace("-", " ")
    if tasks:
        status += f", {len(tasks) - open_n}/{len(tasks)} tasks done"
    names = DOC_FILES[lane]
    context = ["brief.md"] + (["spec.md"] if lane == "standard" else [])
    return {"contract": "define-report/v1", "method": METHOD, "stage": stage, "stages": stages, "lane": lane,
            "ready": ready,
            "gate": {"ok": not errors, "errors": errors, "warnings": warnings,
                     "open_items": open_n + len(question_lines(project))},
            "requirements": requirements, "tasks": tasks,
            "docs": {"how": f"{DOCS_DIR}/plan.md" if lane == "standard" else f"{DOCS_DIR}/brief.md",
                     "decisions": f"{DOCS_DIR}/decisions.md",
                     "context": [f"{DOCS_DIR}/{f}" for f in context],
                     "all": [f"{DOCS_DIR}/{f}" for f in names] + [f"{DOCS_DIR}/{STATE_FILE}"]},
            "next": nxt, "status_line": status}


# ---- gate ----

def set_status(path, value):
    text = read_text(path)
    if text is None:
        return
    lines = text.splitlines(keepends=True)
    if len(lines) > 1 and STATUS_RE.match(lines[1].rstrip("\n")):
        lines[1] = f"Status: {value}\n"
        Path(path).write_text("".join(lines), encoding="utf-8")


def docs_after(lane, stage):
    """Documents whose Status belongs to the stages after `stage`, plus the stage's own ones when asked for by name."""
    d = {"idea": ["brief.md", "spec.md", "plan.md", "tasks.md"],
         "brief-approved": ["spec.md", "plan.md", "tasks.md"]}.get(stage, [])
    return [f for f in d if lane == "standard" or f in ("brief.md", "tasks.md")]


def approval_docs(lane, stage):
    if stage == "brief-approved":
        return ["brief.md", "tasks.md"] if lane == "fast" else ["brief.md"]
    return ["spec.md", "plan.md", "tasks.md"] if lane == "standard" else ["brief.md", "tasks.md"]


def do_gate(project, inp):
    lane, lang = state_of(project)
    stages = STAGES[lane]
    to = STAGE_ALIASES.get(inp["to"], inp["to"])
    approved = inp["approved_by_user"]
    cur = derive_stage(project, lane)
    errors, warnings = [], []
    d = docs_dir(project)
    if to in stages:
        ci, ti = stages.index(cur), stages.index(to)
        if ti > ci + 1:
            errors.append(f"cannot move from {cur} to {to}: would skip {stages[ci + 1]}")
        elif to != "idea":
            errors, warnings = check_stage_level(project, lane, lang, to)
            if ti == len(stages) - 1 and lane == "fast":
                errors += check_build_level(project, lane, lang, pending=True)[0]
                errors = list(dict.fromkeys(errors))
        if not errors and ti > ci and not approved:
            errors.append(APPROVAL_ERROR)
        if not errors and ti > ci:
            for f in approval_docs(lane, to):
                set_status(d / f, "approved")
        elif not errors and ti < ci:
            if approved:
                for f in docs_after(lane, to):
                    set_status(d / f, "draft")
            else:
                warnings.append(f"stage stays {cur}: reopening {to} needs approved_by_user: true")
    elif to == "spec-approved":
        errors.append("fast lane projects have no spec stage")
    elif to == "build":
        errors, warnings = check_build_level(project, lane, lang)
    elif to == "done":
        errors, warnings = check_build_level(project, lane, lang)
        left = [t["id"] for t in tasks_of(project) if not t["done"]]
        if left:
            errors.append(f"{len(left)} open task(s) in tasks.md: {', '.join(left)}")
    else:
        errors.append(f"unknown target {inp['to']!r}; stages: {', '.join(stages)}, build, done")
    return {"contract": "define-gate-result/v1", "ok": not errors, "errors": errors, "warnings": warnings,
            "stage": derive_stage(project, lane)}


# ---- update ----

def do_update(project, inp):
    lane, _ = state_of(project)
    d = docs_dir(project)
    allowed = [f"{DOCS_DIR}/{f}" for f in DOC_FILES[lane]]
    texts, errors, applied = {}, [], 0

    def load(rel):
        if rel not in texts:
            texts[rel] = read_text(Path(project) / rel)
        return texts[rel]

    for i, a in enumerate(inp["actions"]):
        t = a["type"]
        if t in ("task_done", "task_reopen"):
            rel = f"{DOCS_DIR}/tasks.md"
            text = load(rel)
            if text is None:
                errors.append(f"actions[{i}]: {rel} not found")
                continue
            want = "x" if t == "task_done" else " "
            pat = re.compile(r"^(- \[)[ x](\] " + re.escape(a["id"]) + r"(?![0-9])(?::?\s|:|$))", re.M)
            if not pat.search(text):
                errors.append(f"actions[{i}]: task {a['id']} not found in tasks.md")
                continue
            texts[rel] = pat.sub(lambda m: m.group(1) + want + m.group(2), text, count=1)
        elif t == "decision":
            rel = f"{DOCS_DIR}/decisions.md"
            text = load(rel)
            if text is None:
                errors.append(f"actions[{i}]: {rel} not found")
                continue
            first, _, rest = a["text"].strip().partition("\n")
            body = rest.strip() or f"Decision: {first.strip()}"
            texts[rel] = text.rstrip("\n") + f"\n\n## {today()} - {first.strip()[:80]}\n{body}\n"
        else:
            rel = a["doc"]
            if rel not in allowed:
                errors.append(f"actions[{i}]: doc {rel!r} is not one of {', '.join(allowed)}")
                continue
            text = load(rel)
            if text is None:
                errors.append(f"actions[{i}]: {rel} not found")
                continue
            texts[rel] = text.rstrip("\n") + "\n" + a["text"].strip() + "\n"
        applied += 1
    if errors:
        return {"contract": "define-update-result/v1", "ok": False, "applied": 0, "errors": errors}
    for rel, text in texts.items():
        if text is not None:
            Path(project, rel).write_text(text, encoding="utf-8")
    return {"contract": "define-update-result/v1", "ok": True, "applied": applied, "errors": []}


# ---- main ----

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
        result = {"contract": "define-scaffold-result/v1", "status": "fail", "files": [], "stage": "idea",
                  "lane": inp.get("lane", ""), "summary": str(e)}
        code = e.code
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
