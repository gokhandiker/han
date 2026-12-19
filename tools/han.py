#!/usr/bin/env python3
"""Han CLI: registry, project creation, document checks and hook context."""
import argparse
import contextlib
import datetime
import io
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = REPO_ROOT / "templates"
DEFAULTS_DIR = REPO_ROOT / "defaults"

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
COMMAND_RE = re.compile(r"^/[a-z0-9-]+(:[a-z0-9-]+)?$")
LANGS = ("en", "tr")
KINDS = ("personal", "work")
STAGES = ("idea", "spec", "build", "release")
COSTS = ("low", "medium", "high")
PHASES = ("idea", "brief-approved", "spec-approved", "building", "done")
SIDE_PHASES = ("parked", "dropped")
CONTEXT_LIMIT = 2000
FIELD_LIMIT = 160
GITIGNORE = """.DS_Store
.env
.env.*
*.pem
*.key
__pycache__/
node_modules/
build/
dist/
.venv/
"""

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

TEMPLATE_FILES = ["brief.md", "spec.md", "plan.md", "tasks.md", "decisions.md"]
ROOT_TEMPLATE_FILES = ["CLAUDE.md", "README.md"]
FAST_SKIP = {"spec.md", "plan.md"}

TASK_RE = re.compile(r"^- \[( |x)\] T(\d+):?(?: \[P\])? (.*)$")
TASK_LIKE_RE = re.compile(r"^- \[[ xX]\] T")
TASK_REFS_RE = re.compile(r"\((R\d+(?:\s*,\s*R\d+)*)\)\s*$")
REQ_RE = re.compile(r"^###\s+R(\d+)\b")
SCENARIO_RE = re.compile(r"^\s*- WHEN\b.*\bTHEN\b")
STATUS_RE = re.compile(r"^Status:\s*(draft|approved)\s*$")
DECISION_RE = re.compile(r"^Decision:\s*(go|park|drop)\s*$", re.M)


class Fail(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


class Missing(Fail):
    """A data file that does not exist (data home not initialised)."""


def out(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def data_home():
    return Path(os.environ.get("HAN_HOME") or "~/.han").expanduser()


def today():
    value = os.environ.get("HAN_TODAY")
    if value:
        datetime.date.fromisoformat(value)
        return value
    return datetime.date.today().isoformat()


def valid_name(value, what="name"):
    if not isinstance(value, str) or not NAME_RE.match(value):
        raise Fail(f"invalid {what} {value!r}: must match {NAME_RE.pattern}")
    return value


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Missing(f"{path} not found; run `han.py init` first", 2)
    except json.JSONDecodeError as e:
        raise Fail(f"{path} is not valid JSON: {e}", 2)


def write_json(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_config():
    cfg = read_json(data_home() / "config.json")
    if not isinstance(cfg, dict):
        raise Fail("config.json must be an object", 2)
    return cfg


def load_projects():
    data = read_json(data_home() / "projects.json")
    if not isinstance(data, list):
        raise Fail("projects.json must be a list", 2)
    return data


def load_plugins():
    data = read_json(data_home() / "plugins.json")
    if not isinstance(data, list):
        raise Fail("plugins.json must be a list", 2)
    return data


def find_project(name):
    valid_name(name, "project name")
    for p in load_projects():
        if p.get("name") == name:
            return p
    raise Fail(f"unknown project {name!r}")


def next_step(p):
    phase, lane = p.get("phase"), p.get("lane")
    if phase == "idea":
        return "/han:idea"
    if phase == "brief-approved":
        return "/han:spec" if lane == "full" else "/han:build"
    if phase in ("spec-approved", "building"):
        return "/han:build"
    return None


# ---- init / config / roots ----

def cmd_init(args):
    home = data_home()
    home.mkdir(parents=True, exist_ok=True)
    created, missing = [], []
    for fname in ("config.json", "plugins.json"):
        target = home / fname
        if target.exists():
            continue
        src = DEFAULTS_DIR / fname
        if not src.is_file():
            missing.append(str(src))
            continue
        shutil.copyfile(src, target)
        created.append(fname)
    if not (home / "projects.json").exists():
        write_json(home / "projects.json", [])
        created.append("projects.json")
    out({"data_home": str(home), "created": created, "missing_defaults": missing})
    return 0


POLICY_FIELDS = {"public_remote_allowed": "bool", "ai_attribution": "bool", "git_email": "str"}


def parse_policy_value(field, raw):
    if POLICY_FIELDS[field] == "bool":
        if raw.lower() not in ("true", "false"):
            raise Fail(f"{field} must be true or false")
        return raw.lower() == "true"
    if raw.lower() in ("null", "none", ""):
        return None
    if "\n" in raw or "@" not in raw:
        raise Fail("git_email must look like an email address or be null")
    return raw


def cmd_config(args):
    cfg = load_config()
    if args.action == "get":
        if not args.key:
            out(cfg)
            return 0
        cur = cfg
        for part in args.key.split("."):
            if not isinstance(cur, dict) or part not in cur:
                raise Fail(f"unknown key {args.key!r}")
            cur = cur[part]
        out(cur)
        return 0
    if args.value is None or not args.key:
        raise Fail("config set needs a key and a value", 2)
    parts = args.key.split(".")
    if parts == ["language"]:
        if args.value not in LANGS:
            raise Fail(f"language must be one of {', '.join(LANGS)}")
        cfg["language"] = args.value
    elif len(parts) == 3 and parts[0] == "policies" and parts[1] in KINDS and parts[2] in POLICY_FIELDS:
        cfg.setdefault("policies", {}).setdefault(parts[1], {})[parts[2]] = parse_policy_value(parts[2], args.value)
    else:
        raise Fail(f"cannot set {args.key!r}; settable: language, policies.<personal|work>.<{'|'.join(POLICY_FIELDS)}> (use `root` for roots)")
    write_json(data_home() / "config.json", cfg)
    out({"ok": True, "key": args.key})
    return 0


def cmd_root(args):
    cfg = load_config()
    roots = cfg.setdefault("roots", [])
    if args.action == "list":
        out(roots)
        return 0
    valid_name(args.id, "root id")
    if args.action == "remove":
        if not any(r.get("id") == args.id for r in roots):
            raise Fail(f"unknown root {args.id!r}")
        if any(p.get("root") == args.id for p in load_projects()):
            raise Fail(f"root {args.id!r} still has projects")
        cfg["roots"] = [r for r in roots if r.get("id") != args.id]
        write_json(data_home() / "config.json", cfg)
        out({"ok": True, "removed": args.id})
        return 0
    if args.kind not in KINDS:
        raise Fail(f"kind must be one of {', '.join(KINDS)}")
    if any(r.get("id") == args.id for r in roots):
        raise Fail(f"root {args.id!r} already exists; remove it first")
    path = Path(args.path).expanduser()
    if not path.is_absolute():
        raise Fail("root path must be absolute or start with ~")
    path = Path(os.path.normpath(path))
    if path.exists() and not path.is_dir():
        raise Fail(f"root path {path} exists and is not a directory")
    if not path.parent.is_dir():
        raise Fail(f"parent folder {path.parent} does not exist")
    path.mkdir(exist_ok=True)
    entry = {"id": args.id, "path": str(path), "kind": args.kind, "description": args.description or ""}
    roots.append(entry)
    write_json(data_home() / "config.json", cfg)
    out(entry)
    return 0


# ---- projects ----

def render(text, values):
    for k, v in values.items():
        text = text.replace("{{" + k + "}}", v)
    return text


def cmd_new(args):
    name = valid_name(args.name, "project name")
    cfg = load_config()
    lang = args.language or cfg.get("language", "en")
    if lang not in LANGS:
        raise Fail(f"language must be one of {', '.join(LANGS)}")
    if args.lane not in ("full", "fast"):
        raise Fail("lane must be full or fast")
    valid_name(args.root, "root id")
    root = next((r for r in cfg.get("roots", []) if r.get("id") == args.root), None)
    if root is None:
        raise Fail(f"unknown root {args.root!r}")
    kind = root.get("kind")
    projects = load_projects()
    if any(p.get("name") == name for p in projects):
        raise Fail(f"project {name!r} already exists")

    tdir = TEMPLATES_DIR / lang
    wanted = [f for f in TEMPLATE_FILES if not (args.lane == "fast" and f in FAST_SKIP)] + ROOT_TEMPLATE_FILES
    missing = [str(tdir / f) for f in wanted if not (tdir / f).is_file()]
    if missing:
        raise Fail("missing templates: " + ", ".join(missing), 2)

    root_path = Path(root["path"]).expanduser()
    root_path.mkdir(parents=True, exist_ok=True)
    proj = root_path / name
    if proj.resolve().parent != root_path.resolve():
        raise Fail(f"project path {proj} escapes root {root_path}")
    existed = proj.exists()
    if existed and (not proj.is_dir() or any(proj.iterdir())):
        raise Fail(f"folder {proj} exists and is not empty")

    date = today()
    values = {"name": name, "date": date, "kind": kind}
    docs = proj / "han"
    try:
        docs.mkdir(parents=True, exist_ok=True)
        for f in wanted:
            dest = (proj if f in ROOT_TEMPLATE_FILES else docs) / f
            dest.write_text(render((tdir / f).read_text(encoding="utf-8"), values), encoding="utf-8")
        if not (proj / ".gitignore").exists():
            (proj / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
        git = subprocess.run(["git", "init", "-b", "main", str(proj)], capture_output=True, text=True)
        if git.returncode != 0:
            raise Fail("git init failed: " + git.stderr.strip(), 2)
        email = cfg.get("policies", {}).get(kind, {}).get("git_email")
        if email:
            git = subprocess.run(["git", "-C", str(proj), "config", "user.email", email], capture_output=True, text=True)
            if git.returncode != 0:
                raise Fail("git config failed: " + git.stderr.strip(), 2)
    except (Fail, OSError, FileNotFoundError):
        if not existed:
            shutil.rmtree(proj, ignore_errors=True)
        raise
    entry = {"name": name, "path": str(proj), "root": args.root, "kind": kind, "lane": args.lane,
             "phase": "idea", "language": lang, "created": date, "updated": date}
    projects.append(entry)
    write_json(data_home() / "projects.json", projects)
    out({**entry, "docs_dir": str(docs)})
    return 0


def cmd_list(args):
    out([{**p, "next": next_step(p)} for p in load_projects()])
    return 0


def project_at(cwd, projects):
    try:
        here = Path(cwd).expanduser().resolve()
    except OSError:
        return None
    best = None
    for p in projects:
        try:
            pp = Path(p["path"]).resolve()
        except (KeyError, OSError):
            continue
        if here == pp or pp in here.parents:
            if best is None or len(str(pp)) > len(str(Path(best["path"]).resolve())):
                best = p
    return best


def cmd_where(args):
    p = project_at(args.cwd or os.getcwd(), load_projects())
    out({**p, "next": next_step(p)} if p else None)
    return 0


def cmd_phase(args):
    projects = load_projects()
    valid_name(args.project, "project name")
    p = next((x for x in projects if x.get("name") == args.project), None)
    if p is None:
        raise Fail(f"unknown project {args.project!r}")
    target = args.set
    order = [ph for ph in PHASES if not (p["lane"] == "fast" and ph == "spec-approved")]
    if target not in order and target not in SIDE_PHASES:
        raise Fail(f"phase {target!r} is not valid for a {p['lane']} lane project")
    current = p["phase"]
    if target not in SIDE_PHASES and target != current:
        # Resuming from parked/dropped restarts at idea, so only idea or brief-approved are reachable.
        base = order.index(current) if current in order else 0
        idx = order.index(target)
        if idx > base + 1:
            raise Fail(f"cannot move from {current} to {target}: would skip {order[base + 1]}")
        if target == "done":
            open_n = run_check(p, "build")["open_tasks"]
            if open_n:
                raise Fail(f"cannot set done: {open_n} open task(s) in tasks.md")
        stage = {"spec-approved": "spec", "building": "build"}.get(target)
        if stage and idx > base:
            res = run_check(p, stage)
            if not res["ok"]:
                raise Fail(f"gate {target} failed: " + "; ".join(res["errors"]))
    p["phase"] = target
    p["updated"] = today()
    write_json(data_home() / "projects.json", projects)
    out(p)
    return 0


# ---- documents and check ----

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


def read_doc(proj, fname, errors):
    path = Path(proj["path"]) / "han" / fname
    if not path.is_file():
        errors.append(f"{fname}: file not found")
        return None
    return path.read_text(encoding="utf-8")


def status_of(text):
    lines = text.splitlines()
    m = STATUS_RE.match(lines[1]) if len(lines) > 1 else None
    return m.group(1) if m else None


def check_doc(proj, fname, kind, lang, errors):
    text = read_doc(proj, fname, errors)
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
            refs = TASK_REFS_RE.search(m.group(3))
            ids = [r.strip() for r in refs.group(1).split(",")] if refs else []
            tasks.append({"id": "T" + m.group(2), "done": m.group(1) == "x", "refs": ids})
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
                    cur = reqs[rid] = {"scenarios": 0}
            elif line.startswith("### ") or line.startswith("## "):
                cur = None
            elif cur is not None and SCENARIO_RE.match(line):
                cur["scenarios"] += 1
    return reqs


def check_brief(proj, lang, errors, approved):
    text = check_doc(proj, "brief.md", "brief", lang, errors)
    if text is None:
        return
    m = DECISION_RE.search(text)
    if not m:
        errors.append("brief.md: missing 'Decision: go|park|drop' line")
    if approved:
        if status_of(text) != "approved":
            errors.append("brief.md: Status must be approved")
        if m and m.group(1) != "go":
            errors.append(f"brief.md: Decision is {m.group(1)}, must be go")


def check_spec_stage(proj, lang, errors, warnings):
    check_brief(proj, lang, errors, approved=True)
    spec = check_doc(proj, "spec.md", "spec", lang, errors)
    check_doc(proj, "plan.md", "plan", lang, errors)
    tasks_text = check_doc(proj, "tasks.md", "tasks", lang, errors)
    reqs = parse_requirements(spec, lang, errors) if spec else {}
    for rid, r in reqs.items():
        if r["scenarios"] < 1:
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


def run_check(proj, stage):
    lang = proj.get("language")
    if lang not in LANGS:
        try:
            lang = load_config().get("language", "en")
        except Fail:
            lang = "en"
        if lang not in LANGS:
            lang = "en"
    errors, warnings, open_tasks = [], [], 0
    lane = proj.get("lane")
    if stage == "brief":
        check_brief(proj, lang, errors, approved=False)
    elif stage == "spec":
        if lane != "full":
            errors.append("fast lane projects have no spec stage")
        else:
            check_spec_stage(proj, lang, errors, warnings)
    else:
        if lane == "full":
            check_spec_stage(proj, lang, errors, warnings)
            for fname in ("spec.md", "plan.md"):
                path = Path(proj["path"]) / "han" / fname
                if not path.is_file():
                    continue
                text = path.read_text(encoding="utf-8")
                if status_of(text) != "approved":
                    errors.append(f"{fname}: Status must be approved")
                for i, line in enumerate(text.splitlines(), 1):
                    if "[QUESTION]" in line:
                        errors.append(f"{fname}:{i}: unresolved [QUESTION]")
        else:
            check_brief(proj, lang, errors, approved=True)
            text = check_doc(proj, "tasks.md", "tasks", lang, errors)
            if text is not None and not check_tasks(text, errors, warnings):
                errors.append("tasks.md: needs at least one task")
        path = Path(proj["path"]) / "han" / "tasks.md"
        if path.is_file():
            open_tasks = sum(1 for t in parse_tasks(path.read_text(encoding="utf-8")) if not t["done"])
    # Dedupe: build in the full lane can hit the same finding twice.
    errors = list(dict.fromkeys(errors))
    return {"ok": not errors, "errors": errors, "warnings": warnings, "open_tasks": open_tasks}


def cmd_check(args):
    res = run_check(find_project(args.project), args.stage)
    out(res)
    return 0 if res["ok"] else 1


# ---- plugins ----

def validate_plugin(e):
    if not isinstance(e, dict):
        raise Fail("plugin entry must be a JSON object")
    errs = []
    valid_name(e.get("name"), "plugin name")
    if not isinstance(e.get("command"), str) or not COMMAND_RE.match(e["command"]):
        errs.append(f"command must match {COMMAND_RE.pattern}")
    if not isinstance(e.get("summary"), str) or not e["summary"].strip():
        errs.append("summary is required")
    for key, allowed in (("stages", STAGES), ("kinds", KINDS)):
        v = e.get(key)
        if not isinstance(v, list) or not v or not all(x in allowed for x in v):
            errs.append(f"{key} must be a non-empty list within {list(allowed)}")
    for key in ("summary", "use_when", "avoid_when"):
        if key in e and not isinstance(e[key], str):
            if key != "summary":
                errs.append(f"{key} must be a string")
        elif isinstance(e.get(key), str) and len(e[key]) > FIELD_LIMIT:
            errs.append(f"{key} must be at most {FIELD_LIMIT} characters (got {len(e[key])})")
    if "cost" in e and e["cost"] not in COSTS:
        errs.append(f"cost must be one of {list(COSTS)}")
    if errs:
        raise Fail("invalid plugin entry: " + "; ".join(errs))
    keys = ("name", "command", "summary", "stages", "use_when", "avoid_when", "kinds", "cost")
    entry = {k: e[k] for k in keys if k in e}
    entry.setdefault("use_when", "")
    entry.setdefault("avoid_when", "")
    entry.setdefault("cost", "medium")
    entry["added"] = today()
    return entry


def cmd_plugin(args):
    plugins = load_plugins()
    if args.action == "list":
        out(plugins)
        return 0
    if args.action == "remove":
        valid_name(args.name, "plugin name")
        if not any(p.get("name") == args.name for p in plugins):
            raise Fail(f"unknown plugin {args.name!r}")
        write_json(data_home() / "plugins.json", [p for p in plugins if p.get("name") != args.name])
        out({"ok": True, "removed": args.name})
        return 0
    try:
        raw = json.loads(Path(args.file).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise Fail(f"cannot read plugin file: {e}")
    entry = validate_plugin(raw)
    replaced = any(p.get("name") == entry["name"] for p in plugins)
    plugins = [p for p in plugins if p.get("name") != entry["name"]] + [entry]
    write_json(data_home() / "plugins.json", plugins)
    out({**entry, "replaced": replaced})
    return 0


# ---- context / policy ----

def clip(s, n=400):
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def build_context(cwd):
    project = None
    try:
        project = project_at(cwd, load_projects())
    except Missing:
        pass
    except Exception as e:
        print(f"han context: projects: {e}", file=sys.stderr)
    try:
        plugins = load_plugins()
    except Missing:
        plugins = []
    except Exception as e:
        print(f"han context: plugins: {e}", file=sys.stderr)
        plugins = []
    lines = []
    if project:
        nxt = next_step(project) or "none"
        lines.append(clip(f"Han project: {project.get('name')} ({project.get('kind')}, {project.get('lane')} lane, "
                          f"phase {project.get('phase')}); next: {nxt}"))
        plugins = [p for p in plugins if project.get("kind") in p.get("kinds", [])]
    plugins = [p for p in plugins if isinstance(p, dict)]
    if plugins:
        lines.append("Han plugins (propose at a matching stage, ask before running):")
        reserve = 20
        total = sum(len(x) + 1 for x in lines)
        for i, p in enumerate(plugins):
            line = (f"- {clip(str(p.get('command')), 80)} — {','.join(p.get('stages', []))} — "
                    f"use when {clip(str(p.get('use_when', '')), FIELD_LIMIT)}; "
                    f"avoid when {clip(str(p.get('avoid_when', '')), FIELD_LIMIT)}; "
                    f"kinds {','.join(p.get('kinds', []))}; cost {p.get('cost', 'medium')}")
            if total + len(line) + 1 + reserve > CONTEXT_LIMIT:
                lines.append(f"… {len(plugins) - i} more")
                break
            lines.append(line)
            total += len(line) + 1
    text = "\n".join(lines)
    return text[:CONTEXT_LIMIT]


def cmd_context(args):
    try:
        text = build_context(args.cwd or os.getcwd())
        if text:
            print(text)
    except BaseException as e:
        print(f"han context: {e}", file=sys.stderr)
    return 0


def cmd_policy(args):
    p = find_project(args.project)
    policy = load_config().get("policies", {}).get(p["kind"])
    if policy is None:
        raise Fail(f"no policy for kind {p['kind']!r}", 2)
    out({"project": p["name"], "kind": p["kind"], **policy})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="han.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(fn=cmd_init)

    c = sub.add_parser("config")
    c.add_argument("action", choices=["get", "set"])
    c.add_argument("key", nargs="?")
    c.add_argument("value", nargs="?")
    c.set_defaults(fn=cmd_config)

    r = sub.add_parser("root")
    r.add_argument("action", choices=["add", "remove", "list"])
    r.add_argument("--id")
    r.add_argument("--path")
    r.add_argument("--kind")
    r.add_argument("--description")
    r.set_defaults(fn=cmd_root)

    n = sub.add_parser("new")
    n.add_argument("--name", required=True)
    n.add_argument("--root", required=True)
    n.add_argument("--lane", default="full")
    n.add_argument("--language")
    n.set_defaults(fn=cmd_new)

    sub.add_parser("list").set_defaults(fn=cmd_list)

    w = sub.add_parser("where")
    w.add_argument("--cwd")
    w.set_defaults(fn=cmd_where)

    ph = sub.add_parser("phase")
    ph.add_argument("--project", required=True)
    ph.add_argument("--set", required=True)
    ph.set_defaults(fn=cmd_phase)

    ck = sub.add_parser("check")
    ck.add_argument("--project", required=True)
    ck.add_argument("--stage", required=True, choices=["brief", "spec", "build"])
    ck.set_defaults(fn=cmd_check)

    pl = sub.add_parser("plugin")
    pl.add_argument("action", choices=["add", "remove", "list"])
    pl.add_argument("--file")
    pl.add_argument("--name")
    pl.set_defaults(fn=cmd_plugin)

    cx = sub.add_parser("context")
    cx.add_argument("--cwd")
    cx.set_defaults(fn=cmd_context)

    po = sub.add_parser("policy")
    po.add_argument("--project", required=True)
    po.set_defaults(fn=cmd_policy)
    return ap


def validate_args(args):
    if args.cmd == "root":
        if args.action in ("add", "remove") and not args.id:
            raise Fail("--id is required", 2)
        if args.action == "add" and not (args.path and args.kind):
            raise Fail("--path and --kind are required", 2)
    if args.cmd == "plugin":
        if args.action == "add" and not args.file:
            raise Fail("--file is required", 2)
        if args.action == "remove" and not args.name:
            raise Fail("--name is required", 2)


def main(argv=None):
    raw = sys.argv[1:] if argv is None else list(argv)
    try:
        if raw and raw[0] == "context":
            with contextlib.redirect_stderr(io.StringIO()):
                args = build_parser().parse_args(raw)
        else:
            args = build_parser().parse_args(raw)
    except SystemExit as e:
        if raw and raw[0] == "context":
            return 0
        return 0 if e.code in (0, None) else 2
    if args.cmd == "context":
        return cmd_context(args)
    try:
        validate_args(args)
        return args.fn(args)
    except Fail as e:
        print(f"han: {e}", file=sys.stderr)
        return e.code
    except ValueError as e:
        print(f"han: {e}", file=sys.stderr)
        return 2
    except FileNotFoundError as e:
        what = "git executable not found; install git" if e.filename == "git" else str(e)
        print(f"han: {what}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"han: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
