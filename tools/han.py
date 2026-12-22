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
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import han_memory  # noqa: E402

han_memory.H = sys.modules[__name__]

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = REPO_ROOT / "templates"
DEFAULTS_DIR = REPO_ROOT / "defaults"

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
COMMAND_RE = re.compile(r"^/[a-z0-9-]+(:[a-z0-9-]+)?$")
LANGS = ("en", "tr")
KINDS = ("personal", "work")
CORE_STAGES = ("define", "build", "release")
COSTS = ("low", "medium", "high")
PLATFORMS = ("android", "ios", "web", "desktop", "cli", "library")
OSES = ("darwin", "linux", "windows")
ARTIFACT_TYPES = ("apk", "aab", "app", "ipa", "url", "dir", "file")
SLOT_CONTRACTS = {"build.compile": ("compile-input/v1", "compile-report/v1"),
                  "build.verify": ("verify-input/v1", "verify-report/v1")}
SLOTS = ("define",) + tuple(SLOT_CONTRACTS) + ("build.precheck", "build.review", "idea.research", "release.deliver")
DEFINE_CONTRACTS = {"scaffold": ("define-scaffold/v1", "define-scaffold-result/v1"),
                    "report": ("define-report-request/v1", "define-report/v1"),
                    "gate": ("define-gate/v1", "define-gate-result/v1"),
                    "update": ("define-update/v1", "define-update-result/v1")}
DEFINE_ACTIONS = tuple(DEFINE_CONTRACTS)
CONTRACTS = ("compile-input/v1", "compile-report/v1", "verify-input/v1", "verify-report/v1") + tuple(
    c for pair in DEFINE_CONTRACTS.values() for c in pair)
COMPILE_STATUSES = ("ok", "fail", "blocked", "skipped")
VERIFY_STATUSES = ("pass", "fail", "blocked", "skipped")
STEP_STATUSES = ("pass", "warn", "fail", "blocked", "skipped")
PHASES = ("define", "building", "done")
SIDE_PHASES = ("parked", "dropped")
FINAL_PHASES = ("done", "dropped")
LEGACY_LANES = {"full": "standard"}
UPDATE_TYPES = ("task_done", "task_reopen", "decision", "note")
DEFAULT_METHOD = "spec"
CORE_DECISIONS = "han/decisions.md"
KEEP_REPORT_RUNS = 20
DECISIONS_TITLE = {"en": "decisions", "tr": "kararlar"}
BUILTIN_MODULES_DIR = REPO_ROOT / "modules"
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
han/runs/
"""

ROOT_TEMPLATE_FILES = ["CLAUDE.md", "README.md"]
BLOCK_TEMPLATE = "claude-block.md"
CLAUDE_BLOCK_MARKERS = ("<!-- han:start -->", "<!-- han:end -->")
IGNORE_BLOCK_MARKERS = ("# han:start", "# han:end")
IGNORE_BLOCK_BODY = "han/runs/\n"
ARCHIVE_DIR = "han/archive"
CYCLE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")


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
    cfg.setdefault("parallel_devices", False)
    cfg.setdefault("default_method", DEFAULT_METHOD)
    cfg.setdefault("disabled_modules", [])
    cfg.setdefault("intent_guide", True)
    cfg.setdefault("routes", {})
    return cfg


def normalize_project(p):
    """Bring a Han 0.2 project entry (no `method`) up to the 0.3 shape, in memory: the original method module,
    the old phase becomes the stage of the `define` phase, the old lane name is mapped."""
    if not isinstance(p, dict):
        return p
    if "method" in p:
        if "cycle" in p and "cycles" in p and "docs" in p:
            return p
        p = dict(p)
        p.setdefault("cycle", 1)
        p.setdefault("cycles", [])
        p.setdefault("docs", "inside")
        return p
    p = dict(p)
    p.setdefault("cycle", 1)
    p.setdefault("cycles", [])
    p.setdefault("docs", "inside")
    p["method"] = DEFAULT_METHOD
    if p.get("phase") not in PHASES + SIDE_PHASES:
        p["stage"] = p.get("phase")
        p["phase"] = "define"
    p["lane"] = LEGACY_LANES.get(p.get("lane"), p.get("lane"))
    return p


def load_projects():
    data = read_json(data_home() / "projects.json")
    if not isinstance(data, list):
        raise Fail("projects.json must be a list", 2)
    return [normalize_project(p) for p in data]


def load_plugins():
    data = read_json(data_home() / "plugins.json")
    if not isinstance(data, list):
        raise Fail("plugins.json must be a list", 2)
    return data


def docs_base_of(p):
    """The folder that holds the project's `han/` documents: the project itself, or its outside workspace."""
    if p.get("docs") == "outside":
        if not p.get("docs_base"):
            raise Fail(f"project {p.get('name')!r} keeps its documents outside but has no docs_base; "
                       "fix its entry in projects.json", 2)
        return Path(p["docs_base"])
    return Path(p["path"])


def workspaces_dir(cfg):
    raw = cfg.get("workspaces_dir")
    return Path(raw).expanduser() if raw else data_home() / "workspaces"


def find_project(name):
    valid_name(name, "project name")
    for p in load_projects():
        if p.get("name") == name:
            return p
    raise Fail(f"unknown project {name!r}")


def effective_next(p):
    """What to do next, from the method's cached report; the core only decides for the side phases."""
    phase = p.get("phase")
    if phase in FINAL_PHASES:
        return None
    if phase == "parked":
        return {"text": f"Resume with `han.py phase --name {p.get('name')} --to resume`", "command": None}
    nxt = p.get("next")
    if nxt is None and phase == "building":
        return {"text": "Continue building", "command": "/han:build"}
    return nxt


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
    for fname in ("projects.json", "modules.json"):
        if not (home / fname).exists():
            write_json(home / fname, [])
            created.append(fname)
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
    elif parts == ["parallel_devices"]:
        if args.value.lower() not in ("true", "false"):
            raise Fail("parallel_devices must be true or false")
        cfg["parallel_devices"] = args.value.lower() == "true"
    elif parts == ["intent_guide"]:
        if args.value.lower() not in ("true", "false"):
            raise Fail("intent_guide must be true or false")
        cfg["intent_guide"] = args.value.lower() == "true"
    elif len(parts) == 2 and parts[0] == "routes":
        if not isinstance(cfg["routes"], dict):
            raise Fail("routes in config.json must be an object", 2)
        if args.value == "null":
            cfg["routes"].pop(parts[1], None)
        else:
            job, text = han_memory.parse_route(f"{parts[1]}={args.value}")
            cfg["routes"][job] = text
    elif parts == ["workspaces_dir"]:
        path = Path(args.value).expanduser()
        if not path.is_absolute() or "\n" in args.value:
            raise Fail("workspaces_dir must be an absolute path (a leading ~ is fine)")
        check_workspace_location(path, cfg, load_projects())
        cfg["workspaces_dir"] = args.value
    elif parts == ["default_method"]:
        valid_name(args.value, "method")
        resolve_method(args.value, for_new=True)
        cfg["default_method"] = args.value
    elif len(parts) == 3 and parts[0] == "policies" and parts[1] in KINDS and parts[2] in POLICY_FIELDS:
        cfg.setdefault("policies", {}).setdefault(parts[1], {})[parts[2]] = parse_policy_value(parts[2], args.value)
    else:
        raise Fail(f"cannot set {args.key!r}; settable: language, parallel_devices, default_method, intent_guide, routes.<job>, workspaces_dir, policies.<personal|work>.<{'|'.join(POLICY_FIELDS)}> (use `root` for roots)")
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


def clear_folder(path):
    for child in path.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)


def choose_method(cfg, args):
    method = args.method or cfg.get("default_method", DEFAULT_METHOD)
    valid_name(method, "method")
    mod, mentry = resolve_method(method, for_new=True)
    lane = args.lane or mentry["default_lane"]
    if lane not in mentry["lanes"]:
        raise Fail(f"lane {lane!r} is not offered by method {method!r}; lanes: {', '.join(mentry['lanes'])}")
    return method, mod, mentry, lane


def cmd_new(args):
    name = valid_name(args.name, "project name")
    cfg = load_config()
    lang = args.language or cfg.get("language", "en")
    if lang not in LANGS:
        raise Fail(f"language must be one of {', '.join(LANGS)}")
    method, mod, mentry, lane = choose_method(cfg, args)
    valid_name(args.root, "root id")
    root = next((r for r in cfg.get("roots", []) if r.get("id") == args.root), None)
    if root is None:
        raise Fail(f"unknown root {args.root!r}")
    kind = root.get("kind")
    if kind not in mentry["kinds"]:
        raise Fail(f"method {method!r} is not allowed for {kind} projects")
    if mentry.get("roots") and args.root not in mentry["roots"]:
        raise Fail(f"method {method!r} is not allowed in root {args.root!r}")
    projects = load_projects()
    if any(p.get("name") == name for p in projects):
        raise Fail(f"project {name!r} already exists")

    tdir = TEMPLATES_DIR / lang
    missing = [str(tdir / f) for f in ROOT_TEMPLATE_FILES if not (tdir / f).is_file()]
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
    try:
        proj.mkdir(parents=True, exist_ok=True)
        git = subprocess.run(["git", "init", "-b", "main", str(proj)], capture_output=True, text=True)
        if git.returncode != 0:
            raise Fail("git init failed: " + git.stderr.strip(), 2)
        email = cfg.get("policies", {}).get(kind, {}).get("git_email")
        if email:
            git = subprocess.run(["git", "-C", str(proj), "config", "user.email", email], capture_output=True, text=True)
            if git.returncode != 0:
                raise Fail("git config failed: " + git.stderr.strip(), 2)
        sc = run_define(proj, mod, mentry, "scaffold", {"project": str(proj), "name": name, "language": lang,
                                                        "lane": lane, "kind": kind})
        if sc["status"] != "ok":
            raise Fail(f"method {method!r} could not scaffold the project: {sc['summary']}")
        rep = run_define(proj, mod, mentry, "report", {"project": str(proj)})
        if normalize_docs(rep):
            core_decisions_file(proj, name, lang)
        values = {"name": name, "date": date, "kind": kind, "method": method, "lane": sc["lane"],
                  "docs": ", ".join(f"`{d}`" for d in rep["docs"]["all"]) or "(none)",
                  "how": rep["docs"].get("how") or "",
                  "decisions": rep["docs"].get("decisions") or "han/decisions.md"}
        for f in ROOT_TEMPLATE_FILES:
            (proj / f).write_text(render((tdir / f).read_text(encoding="utf-8"), values), encoding="utf-8")
        if not (proj / ".gitignore").exists():
            (proj / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    except (Fail, OSError, FileNotFoundError):
        if not existed:
            shutil.rmtree(proj, ignore_errors=True)
        elif proj.is_dir():
            clear_folder(proj)
        raise
    entry = {"name": name, "path": str(proj), "root": args.root, "kind": kind, "method": method, "lane": sc["lane"],
             "phase": "define", "stage": sc["stage"], "language": lang, "created": date, "updated": date,
             "platforms": detect_platforms(proj), "platforms_manual": False, "module_prefs": {},
             "docs": "inside", "docs_base": str(proj)}
    apply_report(entry, rep)
    projects.append(entry)
    write_json(data_home() / "projects.json", projects)
    out({**entry, "docs_dir": str(proj / "han"), "docs": rep["docs"], "docs_mode": "inside",
         "guides": method_guides(mod, mentry)})
    return 0


# ---- adopt / detach / cycle ----

def read_bytes_or_none(path):
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        return None


def decode_text(raw, path):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Fail(f"{path} is not valid UTF-8; Han will not edit it")


def find_block(text, markers, label="file", strict=True):
    """(start, end) of the marked block, `end` after the closing line, or None. Markers count only as whole lines:
    anything else (an inline mention, `# han:startup`, a second pair) is ambiguous and refused."""
    starts, ends, offset = [], [], 0
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        if stripped == markers[0]:
            starts.append(offset)
        elif stripped == markers[1]:
            ends.append((offset, len(line)))
        offset += len(line)
    mentions = text.count(markers[0]) + text.count(markers[1])
    if not starts and not ends:
        if mentions and strict:
            raise Fail(f"{label} mentions {markers[0]!r} or {markers[1]!r} outside a block of its own; "
                       "remove or reword that mention first")
        return None
    if len(starts) == 1 and len(ends) == 1 and mentions == 2 and starts[0] < ends[0][0]:
        return starts[0], ends[0][0] + ends[0][1]
    raise Fail(f"{label} has Han markers that are not exactly one start and one end line ({markers[0]!r}, "
               f"{markers[1]!r}); fix them first")


def put_block(text, markers, body, label="file"):
    """Append the marked block (or replace an existing one in place).
    -> (new text, "created"|"appended"|"replaced", the separator inserted before the block)"""
    block = f"{markers[0]}\n{body.strip(chr(10))}\n{markers[1]}\n"
    found = find_block(text, markers, label)
    if found:
        return text[:found[0]] + block + text[found[1]:], "replaced", ""
    if not text:
        return block, "created", ""
    sep = "\n" if text.endswith("\n") else "\n\n"
    return text + sep + block, "appended", sep


def remove_block(text, markers, sep="\n", label="file"):
    """The text without the marked block and the separator put before it, or None when there is no block."""
    found = find_block(text, markers, label, strict=False)
    if not found:
        return None
    before = text[:found[0]]
    if sep and before.endswith(sep):
        before = before[:-len(sep)]
    return before + text[found[1]:]


def git_run(path, *argv):
    return subprocess.run(["git", "-C", str(path), *argv], capture_output=True, text=True)


def is_git_worktree(path):
    r = git_run(path, "rev-parse", "--is-inside-work-tree")
    if r.returncode == 0:
        return r.stdout.strip() == "true"
    if "not a git repository" in r.stderr:
        return False
    raise Fail("git could not inspect the folder: " + r.stderr.strip(), 2)


def fold(path):
    """A comparable form of a path: real path, normalised, case-folded where the filesystem usually is."""
    real = os.path.normcase(os.path.realpath(path))
    return real.casefold() if sys.platform in ("darwin", "win32") else real


def same_path(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return fold(a) == fold(b)


def within(child, parent):
    """True when `child` is `parent` or inside it."""
    c, p = fold(child), fold(parent).rstrip(os.sep)
    return c == p or c.startswith(p + os.sep) or same_path(child, parent)


def han_owned_folders(cfg, projects):
    """(label, path) of folders Han itself uses: data home, the workspaces folder and every outside documents folder."""
    res = [("Han's data home", data_home()), ("the workspaces folder", workspaces_dir(cfg))]
    for p in projects:
        if p.get("docs") == "outside" and p.get("docs_base"):
            res.append((f"the documents of project {p.get('name')!r}", Path(p["docs_base"])))
    return res


def registered_places(cfg, projects):
    """(label, path) of every registered project and configured root."""
    res = []
    for p in projects:
        if p.get("path"):
            res.append((f"the registered project {p.get('name')!r}", Path(p["path"])))
    for r in cfg.get("roots", []):
        res.append((f"the root {r.get('id')!r}", Path(r["path"]).expanduser()))
    return res


def check_workspace_location(ws_dir, cfg, projects, extra=()):
    """Refuse a workspaces folder that is a symlink or overlaps any project, root or Han folder."""
    if Path(ws_dir).is_symlink():
        raise Fail(f"{ws_dir} is a symbolic link; use a real folder")
    for label, other in list(registered_places(cfg, projects)) + [("the project folder", e) for e in extra]:
        if within(ws_dir, other) or within(other, ws_dir):
            raise Fail(f"{ws_dir} overlaps {label} ({other}); choose a separate folder")
    if within(data_home(), ws_dir):
        raise Fail(f"{ws_dir} contains Han's data home; choose a separate folder")


def check_adopt_path(raw_path, cfg, projects, inside_mode=True):
    """The resolved folder to adopt, or a refusal."""
    raw = Path(raw_path).expanduser()
    if not raw.is_dir():
        raise Fail(f"{raw} does not exist or is not a directory")
    path = raw.resolve()
    if path == Path(path.anchor) or same_path(path, os.path.expanduser("~")):
        raise Fail(f"refusing to adopt {path}: it is the filesystem root or the home folder")
    for r in cfg.get("roots", []):
        rp = Path(r["path"]).expanduser()
        if same_path(path, rp):
            raise Fail(f"{path} is the project root {r.get('id')!r} itself; adopt a project folder inside it")
        if within(rp, path):
            raise Fail(f"{path} contains the project root {r.get('id')!r}; adopt a project folder inside it")
    for p in projects:
        if not p.get("path"):
            continue
        pp = Path(p["path"])
        if within(path, pp):
            raise Fail(f"{path} is, or is inside, the registered project {p.get('name')!r}")
        if within(pp, path):
            raise Fail(f"{path} contains the registered project {p.get('name')!r}")
    for label, folder in han_owned_folders(cfg, projects):
        if within(path, folder) or within(folder, path):
            raise Fail(f"{path} overlaps {label} ({folder}); Han's own folders cannot be adopted")
    if inside_mode and ((path / "han").exists() or (path / "han").is_symlink()):
        raise Fail(f"{path / 'han'} already exists; this folder looks managed already")
    return path


def adopt_kind(args, cfg, path):
    """-> (root id or None, kind): from --root, else the root containing the path, else --kind."""
    roots = cfg.get("roots", [])
    if args.root:
        valid_name(args.root, "root id")
        root = next((r for r in roots if r.get("id") == args.root), None)
        if root is None:
            raise Fail(f"unknown root {args.root!r}")
        return root["id"], root.get("kind")
    containing = [r for r in roots if within(path, Path(r["path"]).expanduser())]
    if containing:
        root = max(containing, key=lambda r: len(str(Path(r["path"]).expanduser().resolve())))
        if args.kind and args.kind != root.get("kind"):
            raise Fail(f"{path} is inside root {root['id']!r} (kind {root.get('kind')}); --kind {args.kind} disagrees")
        return root["id"], root.get("kind")
    if args.kind:
        return None, args.kind
    raise Fail(f"{path} is not inside a configured root; pass --kind personal|work (or --root ID)")


def snapshot_top(path):
    """Top-level names of a folder, with the modification time of `han/` when there is one."""
    names = {n: None for n in os.listdir(path)}
    han = Path(path) / "han"
    if han.exists() or han.is_symlink():
        names["han"] = os.lstat(han).st_mtime_ns
    return names


def leaked_since(path, snap):
    """(new top-level names, whether an existing `han/` changed) since `snap`."""
    now = snapshot_top(path)
    new = sorted(n for n in now if n not in snap)
    changed = "han" in snap and now.get("han") != snap["han"]
    return new, changed


def remove_new_entries(path, snap):
    for n in os.listdir(path):
        if n in snap:
            continue
        target = Path(path) / n
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target, ignore_errors=True)
        else:
            target.unlink(missing_ok=True)


def check_not_leaked(path, snap, what):
    new, changed = leaked_since(path, snap)
    if new or changed:
        raise Fail(f"{what} wrote into the project folder ({', '.join(new) or 'han/'}): the method does not honour "
                   "docs_base; nothing was kept")


def commit_workspace(ws, message, cfg, kind):
    """Commit everything in the workspace (no AI attribution). -> a warning text, or None when it worked."""
    cmd = ["git", "-C", str(ws), "-c", "commit.gpgsign=false"]
    email = cfg.get("policies", {}).get(kind, {}).get("git_email")
    if email:
        # persist it in the workspace repo so later commits (the build skill) use the same identity
        git_run(ws, "config", "user.email", email)
        cmd += ["-c", f"user.email={email}"]
    elif not git_run(ws, "config", "user.email").stdout.strip():
        cmd += ["-c", "user.email=han@localhost"]
    if not git_run(ws, "config", "user.name").stdout.strip():
        cmd += ["-c", "user.name=Han"]
    for argv in (["add", "-A"], ["commit", "--no-verify", "-q", "-m", message]):
        r = subprocess.run(cmd + argv, capture_output=True, text=True)
        if r.returncode != 0:
            return f"could not commit in the workspace {ws}: {r.stderr.strip() or r.stdout.strip()}"
    return None


def cmd_adopt(args):
    name = valid_name(args.name, "project name")
    cfg = load_config()
    lang = args.language or cfg.get("language", "en")
    if lang not in LANGS:
        raise Fail(f"language must be one of {', '.join(LANGS)}")
    outside = args.docs != "inside"
    method, mod, mentry, lane = choose_method(cfg, args)
    if outside and not mentry.get("docs_base"):
        raise Fail(f"method {method!r} does not declare docs_base support, so it cannot keep documents outside the "
                   "project; adopt with `--docs inside` or use another method")
    projects = load_projects()
    if any(p.get("name") == name for p in projects):
        raise Fail(f"project {name!r} already exists")
    path = check_adopt_path(args.path, cfg, projects, inside_mode=not outside)
    root_id, kind = adopt_kind(args, cfg, path)
    if kind not in KINDS:
        raise Fail(f"unknown project kind {kind!r}")
    if kind not in mentry["kinds"]:
        raise Fail(f"method {method!r} is not allowed for {kind} projects")
    if mentry.get("roots") and root_id not in mentry["roots"]:
        raise Fail(f"method {method!r} is not allowed in root {root_id!r}")
    template = TEMPLATES_DIR / lang / BLOCK_TEMPLATE
    if not outside and not template.is_file():
        raise Fail(f"missing template: {template}", 2)
    git_existed = (path / ".git").exists() or (path / ".git").is_symlink()
    if not is_git_worktree(path):
        if args.git_init and git_existed:
            raise Fail(f"a .git exists in {path} but is not a valid repository; repair it yourself "
                       "(Han will not run git init over it)", 2)
        if not args.git_init:
            raise Fail(f"{path} is not a git work tree: run `git init` yourself or pass `--git-init`", 2)
    workspace = None
    if outside:
        ws_root = workspaces_dir(cfg)
        check_workspace_location(ws_root, cfg, projects, extra=[path])
        workspace = ws_root.resolve() / name
        if workspace.is_symlink() or (ws_root / name).is_symlink():
            raise Fail(f"workspace {ws_root / name} is a symbolic link; use a real folder")
        if workspace.exists() and (not workspace.is_dir() or any(workspace.iterdir())):
            raise Fail(f"workspace {workspace} already exists and is not empty; to adopt again after a detach, "
                       "move or remove that folder first")
    base = workspace or path

    claude_path, ignore_path = path / "CLAUDE.md", path / ".gitignore"
    orig = {claude_path: None, ignore_path: None}
    claude_text = ignore_text = ""
    if not outside:
        for f in (claude_path, ignore_path):
            if f.is_symlink():
                raise Fail(f"{f} is a symbolic link; Han will not write through it")
            orig[f] = read_bytes_or_none(f)
        claude_text = decode_text(orig[claude_path], claude_path) if orig[claude_path] is not None else ""
        ignore_text = decode_text(orig[ignore_path], ignore_path) if orig[ignore_path] is not None else ""
        # Validate the markers before anything is created.
        find_block(claude_text, CLAUDE_BLOCK_MARKERS, "CLAUDE.md")
        find_block(ignore_text, IGNORE_BLOCK_MARKERS, ".gitignore")
    date = today()
    git_inited = workspace_made = False
    wrote = {}
    snap = None
    warnings = []
    try:
        if not is_git_worktree(path):
            r = subprocess.run(["git", "init", "-b", "main", str(path)], capture_output=True, text=True)
            if r.returncode != 0:
                raise Fail("git init failed: " + r.stderr.strip(), 2)
            git_inited = True
        want = cfg.get("policies", {}).get(kind, {}).get("git_email")
        have = git_run(path, "config", "user.email").stdout.strip()
        if want and have != want:
            warnings.append(f"policy git_email for {kind} is {want!r} but the repository's effective user.email is "
                            f"{have or '(unset)'!r}; Han does not change it")
        if outside:
            snap = snapshot_top(path)
            workspace_made = not workspace.exists()
            workspace.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(["git", "init", "-b", "main", str(workspace)], capture_output=True, text=True)
            if r.returncode != 0:
                raise Fail("git init of the workspace failed: " + r.stderr.strip(), 2)
            (workspace / ".gitignore").write_text(IGNORE_BLOCK_BODY, encoding="utf-8")
        sc = run_define(path, mod, mentry, "scaffold", {"project": str(path), "name": name, "language": lang,
                                                        "lane": lane, "kind": kind, "existing": True}, base=base)
        if sc["status"] != "ok":
            raise Fail(f"method {method!r} could not scaffold the project: {sc['summary']}")
        rep = run_define(path, mod, mentry, "report", {"project": str(path)}, base=base)
        if outside:
            check_not_leaked(path, snap, f"method {method!r}")
        if normalize_docs(rep):
            core_decisions_file(base, name, lang)
        seps = {}
        if outside:
            touched = {"project": "untouched" if not git_inited else "git init only", "git_init": git_inited,
                       "workspace": str(workspace)}
        else:
            values = {"name": name, "date": date, "kind": kind, "method": method, "lane": sc["lane"],
                      "docs": ", ".join(f"`{d}`" for d in rep["docs"]["all"]) or "(none)",
                      "how": rep["docs"].get("how") or "",
                      "decisions": rep["docs"].get("decisions") or CORE_DECISIONS}
            claude_new, claude_how, seps["claude"] = put_block(
                claude_text, CLAUDE_BLOCK_MARKERS, render(template.read_text(encoding="utf-8"), values), "CLAUDE.md")
            ignore_new, ignore_how, seps["ignore"] = put_block(
                ignore_text, IGNORE_BLOCK_MARKERS, IGNORE_BLOCK_BODY, ".gitignore")
            for f, new in ((claude_path, claude_new), (ignore_path, ignore_new)):
                if read_bytes_or_none(f) != orig[f]:
                    raise Fail(f"{f} changed while Han was adopting the project; nothing of yours was overwritten")
            for f, new in ((claude_path, claude_new), (ignore_path, ignore_new)):
                data = new.encode("utf-8")
                f.write_bytes(data)
                wrote[f] = data
            touched = {"CLAUDE.md": claude_how, ".gitignore": ignore_how, "git_init": git_inited}
        entry = {"name": name, "path": str(path), "root": root_id, "kind": kind, "method": method, "lane": sc["lane"],
                 "phase": "define", "stage": sc["stage"], "language": lang, "created": date, "updated": date,
                 "platforms": detect_platforms(path), "platforms_manual": False, "module_prefs": {},
                 "adopted": True, "cycle": 1, "cycles": [], "cycle_started": date,
                 "docs": "outside" if outside else "inside", "docs_base": str(base),
                 "claude_md_created": (not outside) and orig[claude_path] is None,
                 "gitignore_created": (not outside) and orig[ignore_path] is None,
                 "claude_md_sep": seps.get("claude", ""), "gitignore_sep": seps.get("ignore", "")}
        apply_report(entry, rep)
        projects.append(entry)
        write_json(data_home() / "projects.json", projects)
    except BaseException as exc:
        leaked = leaked_since(path, snap)[0] if outside and snap is not None else []
        if outside:
            if workspace_made:
                shutil.rmtree(workspace, ignore_errors=True)
            elif workspace.is_dir():
                clear_folder(workspace)
            if snap is not None:
                remove_new_entries(path, snap)
        else:
            shutil.rmtree(path / "han", ignore_errors=True)
            for f, data in wrote.items():
                if read_bytes_or_none(f) == data:
                    if orig[f] is None:
                        f.unlink(missing_ok=True)
                    else:
                        f.write_bytes(orig[f])
        if git_inited:
            shutil.rmtree(path / ".git", ignore_errors=True)
        if leaked and isinstance(exc, Fail):
            raise Fail(f"{exc}; the method also wrote into the project ({', '.join(leaked)}), which was removed",
                       exc.code) from exc
        raise
    if outside:
        warning = commit_workspace(workspace, f"Han: adopt {name} (cycle 1)", cfg, kind)
        if warning:
            warnings.append(warning)
    out({**entry, "docs_dir": str(base / "han"), "docs": rep["docs"], "docs_mode": entry["docs"],
         "guides": method_guides(mod, mentry),
         "warnings": warnings, "touched": touched})
    return 0


def cmd_detach(args):
    p = find_project(args.name)
    path = Path(p["path"])
    pending = {}
    if p.get("adopted") and p.get("docs") != "outside" and path.is_dir():
        for fname, markers, created_key, sep_key in (
                ("CLAUDE.md", CLAUDE_BLOCK_MARKERS, "claude_md_created", "claude_md_sep"),
                (".gitignore", IGNORE_BLOCK_MARKERS, "gitignore_created", "gitignore_sep")):
            f = path / fname
            if f.is_symlink():
                continue
            raw = read_bytes_or_none(f)
            if raw is None:
                continue
            sep = p.get(sep_key)
            new = remove_block(decode_text(raw, f), markers, "\n" if sep is None else sep, fname)
            if new is not None:
                pending[f] = (new, bool(p.get(created_key)) and not new.strip())
    removed = {}
    for f, (new, delete) in pending.items():  # every file was validated above; now edit
        if delete:
            f.unlink()
            removed[f.name] = "deleted"
        else:
            f.write_bytes(new.encode("utf-8"))
            removed[f.name] = "block removed"
    projects = [x for x in load_projects() if x.get("name") != p["name"]]
    write_json(data_home() / "projects.json", projects)
    base = docs_base_of(p)
    han_kept = (base / "han").is_dir()
    where = f"the workspace {base}" if base != path else "the han/ folder"
    out({"detached": p["name"], "path": str(path), "adopted": bool(p.get("adopted")), "removed": removed,
         "han_kept": han_kept, "docs_base": str(base),
         "message": (f"Unregistered {p['name']}. The documents were left in place in {where}; to adopt the folder "
                     "again, move or remove them first" if han_kept else f"Unregistered {p['name']}.")})
    return 0


def list_files_under(base, skip):
    """Relative posix paths of files and symlinks under `base`, not entering the `skip` folders (relative names)."""
    res = set()
    for dirpath, dirnames, filenames in os.walk(base):
        rel = Path(dirpath).relative_to(base)
        dirnames[:] = [d for d in dirnames if (rel / d).as_posix() not in skip]
        for d in dirnames:
            if (Path(dirpath) / d).is_symlink():
                res.add((rel / d).as_posix())
        for f in filenames:
            res.add((rel / f).as_posix())
    return res


def archive_dirs(project):
    base = Path(project) / ARCHIVE_DIR
    if not base.is_dir():
        return []
    return [f"{ARCHIVE_DIR}/{d.name}" for d in sorted(base.iterdir()) if d.is_dir()]


DATED_ENTRY_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2}): (.*\S)\s*$")


def seed_decisions(source, dest_base, name, language):
    """Create the project-level decisions log from the dated list entries of an archived document (if it is missing)."""
    dest = Path(dest_base) / CORE_DECISIONS
    if dest.exists():
        return
    entries, cur = [], None
    try:
        lines = Path(source).read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        m = DATED_ENTRY_RE.match(line)
        if m:
            cur = [m.group(1), m.group(2), []]
            entries.append(cur)
        elif cur is not None and line.startswith("  ") and line.strip():
            cur[2].append(line.strip())
        else:
            cur = None
    core_decisions_file(dest_base, name, language)
    text = dest.read_text(encoding="utf-8").rstrip("\n")
    for date, first, rest in entries:
        body = "\n".join(rest) or first
        text += f"\n\n## {date} - {first[:80]}\n{body}"
    dest.write_text(text + "\n", encoding="utf-8")


def cmd_cycle(args):
    p = find_project(args.name)
    slug = args.title
    if not isinstance(slug, str) or not CYCLE_SLUG_RE.match(slug):
        raise Fail(f"invalid title {slug!r}: must match {CYCLE_SLUG_RE.pattern}")
    if p["phase"] not in FINAL_PHASES:
        raise Fail(f"cannot start a new cycle while the project is {p['phase']}: finish it (done) or drop it first")
    mod, entry = project_method(p)
    outside = p.get("docs") == "outside"
    if outside and not entry.get("docs_base"):
        raise Fail(f"method {p['method']!r} does not declare docs_base support; its outside documents cannot be cycled")
    code_dir = Path(p["path"])
    project = docs_base_of(p)
    rep = define_report(p, mod, entry, save=False)
    han_dir = project / "han"
    archive_rel = f"{ARCHIVE_DIR}/{today()}-{slug}"
    archive = project / archive_rel
    if archive.exists() or archive.is_symlink():
        raise Fail(f"{archive_rel} already exists; pick another title")
    docs = rep["docs"]
    keep = docs.get("decisions")
    moves = []
    for rel in docs["all"]:
        if rel == keep or rel.startswith((ARCHIVE_DIR + "/", "han/runs/")) or not rel.startswith("han/"):
            continue
        src = project / rel
        if not (src.exists() or src.is_symlink()):
            continue
        if ".." in Path(rel).parts or not inside(src.parent, han_dir):
            raise Fail(f"{rel} would leave han/; refusing to move it")
        if src.is_symlink() or not inside(src, han_dir):
            raise Fail(f"{rel} is a link out of han/; refusing to move it")
        moves.append((src, archive / Path(rel).relative_to("han")))
    if not moves:
        raise Fail("nothing to archive: none of the method's documents exist")
    leftover = list_files_under(han_dir, {"runs", "archive"})
    made_archive_root = not (project / ARCHIVE_DIR).exists()
    snap = snapshot_top(code_dir) if outside else None
    how_rel = docs.get("how")
    done = []
    try:
        for src, dst in moves:
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, dst)
            done.append((src, dst))
        if how_rel and keep == CORE_DECISIONS:
            seed_decisions(archive / Path(how_rel).relative_to("han"), project, p["name"], p.get("language", "en"))
        sc = run_define(code_dir, mod, entry, "scaffold",
                        {"project": str(code_dir), "name": p["name"], "language": p.get("language", "en"),
                         "lane": p["lane"], "kind": p["kind"], "existing": True,
                         "archives": archive_dirs(project)}, base=project)
        if sc["status"] != "ok":
            raise Fail(f"method {p['method']!r} could not scaffold the new cycle: {sc['summary']}")
        rep2 = define_report(p, mod, entry, save=False)
        if outside:
            check_not_leaked(code_dir, snap, f"method {p['method']!r}")
        if normalize_docs(rep2):
            core_decisions_file(project, p["name"], p.get("language", "en"))
        started = p.get("cycle_started") or p.get("created") or today()
        p["cycles"] = list(p.get("cycles") or []) + [{"cycle": p.get("cycle", 1), "title": slug,
                                                      "archived_to": archive_rel, "started": started,
                                                      "finished": p.get("updated") or today()}]
        p["cycle"] = p.get("cycle", 1) + 1
        p["cycle_started"] = today()
        p["phase"] = "define"
        p["stage"] = sc["stage"]
        p["lane"] = sc["lane"]
        p.pop("parked_from", None)
        apply_report(p, rep2)
        p["updated"] = today()
        save_project(p)
    except BaseException as exc:
        leaked = leaked_since(code_dir, snap)[0] if snap is not None else []
        for f in sorted(list_files_under(han_dir, {"runs", "archive"}) - leftover, reverse=True):
            target = han_dir / f
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink(missing_ok=True)
        for src, dst in reversed(done):
            src.parent.mkdir(parents=True, exist_ok=True)
            os.replace(dst, src)
        shutil.rmtree(archive, ignore_errors=True)
        if made_archive_root:
            shutil.rmtree(project / ARCHIVE_DIR, ignore_errors=True)
        if snap is not None:
            remove_new_entries(code_dir, snap)
        if leaked and isinstance(exc, Fail):
            raise Fail(f"{exc}; the method also wrote into the project ({', '.join(leaked)}), which was removed",
                       exc.code) from exc
        raise
    warning = None
    if outside:
        warning = commit_workspace(project, f"Han: archive cycle {p['cycle'] - 1} ({slug}), start cycle {p['cycle']}",
                                   load_config(), p["kind"])
    out({**p, "next": effective_next(p), "archived_to": archive_rel, "docs": rep2["docs"],
         "guides": method_guides(mod, entry), "archives": archive_dirs(project),
         "warnings": [warning] if warning else []})
    return 0


def cmd_list(args):
    out([{**p, "next": effective_next(p)} for p in load_projects()])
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
        if within(here, pp):
            if best is None or len(str(pp)) > len(str(Path(best["path"]).resolve())):
                best = p
    return best


def cmd_where(args):
    p = project_at(args.cwd or os.getcwd(), load_projects())
    out({**p, "next": effective_next(p), "docs_base": str(docs_base_of(p)),
         "docs_dir": str(docs_base_of(p) / "han")} if p else None)
    return 0


# ---- define slot: running the method module ----

def resolve_method(name, for_new=False):
    """The method module for `name` and its define entry, or a refusal with a hint."""
    code = 1 if for_new else 3
    mod = next((m for m in load_modules() if m.get("name") == name), None)
    if mod is None:
        raise Fail(f"method module {name!r} is not registered; run `module add --path <dir>` "
                   "or pick another with --method (see `define methods`)", code)
    if mod.get("disabled"):
        raise Fail(f"method module {name!r} is disabled; run `module enable --name {name}`", code)
    entry = next((s for s in mod["manifest"]["slots"] if s["slot"] == "define"), None)
    if entry is None:
        raise Fail(f"module {name!r} does not fill the define slot", code)
    stale = stale_reason(mod)
    if stale:
        raise Fail(f"method module {name!r} is {stale_blocker(stale)}", 3)
    blockers = [missing_reason(m) for m in missing_requirements(entry)]
    if entry.get("os") and current_os() not in entry["os"]:
        blockers.append("os not supported")
    if blockers:
        raise Fail(f"method module {name!r} is unavailable: {'; '.join(blockers)}", 3)
    return mod, entry


def project_method(p):
    return resolve_method(p.get("method"), for_new=False)


def method_guides(mod, entry):
    root = Path(mod["root"])
    res = {}
    for key in GUIDE_KEYS:
        raw = entry.get("guides", {}).get(key)
        path = root / raw[len(MODULE_ROOT_PREFIX):] if raw else None
        res[key] = str(path) if path and path.is_file() and inside(path, root) else None
    return res


def run_define(project, mod, entry, action, fields, base=None):
    """Write input.json, run the method's entry, validate output.json against the action's contract and return it.
    A module that cannot run (timeout, cannot start) is `blocked` (exit 3); invalid output is exit 1."""
    in_name, out_name = DEFINE_CONTRACTS[action]
    project = Path(project)
    base = Path(base) if base else project
    if not project.is_dir():
        raise Fail(f"project folder {project} does not exist; restore it, or drop the project with "
                   "`phase --to dropped`", 2)
    if not base.is_dir():
        raise Fail(f"documents folder {base} does not exist; restore it, or drop the project with "
                   "`phase --to dropped`", 2)
    fields = {**fields, "docs_base": str(base)}
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    runs_dir = base / "han" / "runs"
    out_dir = runs_dir / stamp / f"define-{action}"
    out_dir.mkdir(parents=True)
    input_path, output_path = out_dir / "input.json", out_dir / "output.json"
    write_json(input_path, {"contract": in_name, **fields})
    argv = substitute(entry["entry"]["argv"], {"${MODULE_ROOT}": mod["root"], "{input}": str(input_path),
                                               "{output}": str(output_path), "{action}": action,
                                               "{project}": str(project)})
    code, problem = run_process(argv, str(project), entry["timeout_s"], out_dir / "runner.log")
    label = f"method {mod['name']} {action}"
    if problem == "timeout":
        raise Fail(f"{label}: timed out after {entry['timeout_s']} s (see {out_dir})", 3)
    if problem:
        raise Fail(f"{label}: {problem}", 3)
    try:
        result = json.loads(output_path.read_text(encoding="utf-8"))
        errors = validate_contract(out_name, result, project=str(base))
    except OSError:
        result, errors = None, [f"output.json was not written (exit {code}; see {out_dir / 'runner.log'})"]
    except json.JSONDecodeError as e:
        result, errors = None, [f"output.json is not valid JSON: {e}"]
    if action != "report":
        status = "invalid" if errors else ("ok" if result.get("ok", result.get("status") == "ok") else "refused")
        runs_dir.mkdir(parents=True, exist_ok=True)
        with open(runs_dir / "index.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": datetime.datetime.now().isoformat(timespec="seconds"), "module": mod["name"],
                                "slot": "define", "action": action, "status": status, "exit_code": code,
                                "run": stamp, "run_dir": str(out_dir)}, ensure_ascii=False) + "\n")
    if errors:
        raise Fail(f"{label}: invalid output: " + "; ".join(errors[:3]), 1)
    if action == "report":
        prune_report_runs(runs_dir)
    return result


def prune_report_runs(runs_dir, keep=KEEP_REPORT_RUNS):
    """Reports run on every status call: keep only the newest `keep` report folders."""
    try:
        folders = sorted(d for d in runs_dir.glob("*/define-report") if d.is_dir())
        for d in folders[:-keep] if len(folders) > keep else []:
            shutil.rmtree(d, ignore_errors=True)
            with contextlib.suppress(OSError):
                d.parent.rmdir()
    except OSError:
        pass


def normalize_docs(rep):
    """Fill `docs.context` (default: all documents) and, when the method names no decisions document (or names its
    how-document as the decisions log), the core's own. Returns True when the core keeps the decisions document."""
    docs = rep["docs"]
    core_owned = docs.get("decisions") is None or docs.get("decisions") == docs.get("how")
    if core_owned:
        docs["decisions"] = CORE_DECISIONS
        if CORE_DECISIONS not in docs["all"]:
            docs["all"] = docs["all"] + [CORE_DECISIONS]
    if docs.get("context") is None:
        docs["context"] = list(docs["all"])
    return core_owned


def core_decisions_file(project, name, language):
    path = Path(project) / CORE_DECISIONS
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {name} — {DECISIONS_TITLE.get(language, 'decisions')}\n", encoding="utf-8")
    return path


def core_decision_text(a):
    first, _, rest = a["text"].strip().partition("\n")
    body = rest.strip() or first.strip()
    return f"## {today()} - {first.strip()[:80]}\n{body}\n"


def apply_report(p, rep):
    """Mirror what the core needs from a define report into the project entry (mutates `p`)."""
    p["stage"] = rep["stage"]
    p["lane"] = rep["lane"]
    p["status_line"] = rep["status_line"]
    p["next"] = rep.get("next")


def save_project(p):
    projects = load_projects()
    for i, x in enumerate(projects):
        if x.get("name") == p["name"]:
            projects[i] = p
            break
    else:
        raise Fail(f"unknown project {p['name']!r}")
    write_json(data_home() / "projects.json", projects)


def define_report(p, mod, entry, save=True):
    rep = run_define(p["path"], mod, entry, "report", {"project": str(Path(p["path"]))}, base=docs_base_of(p))
    normalize_docs(rep)
    apply_report(p, rep)
    if save:
        save_project(p)
    return rep


def define_gate(p, mod, entry, to, approved):
    res = run_define(p["path"], mod, entry, "gate", {"project": str(Path(p["path"])), "to": to,
                                                    "approved_by_user": bool(approved)}, base=docs_base_of(p))
    p["stage"] = res["stage"]
    return res


def open_tasks(rep):
    return [t for t in rep["tasks"] if not t["done"]]


def not_ready_text(rep):
    errors = rep["gate"]["errors"]
    if errors:
        return "; ".join(errors)
    if not rep["requirements"]:
        return "no requirements"
    return f"stage {rep['stage']} is not the last stage ({rep['stages'][-1]})"


PHASE_TARGETS = ("define", "building", "done", "parked", "dropped", "resume")


def cmd_phase(args):
    valid_name(args.name, "project name")
    p = next((x for x in load_projects() if x.get("name") == args.name), None)
    if p is None:
        raise Fail(f"unknown project {args.name!r}")
    target, _, stage_t = args.to.partition(":")
    if target not in PHASE_TARGETS or (target == "define") != bool(stage_t):
        raise Fail(f"invalid phase target {args.to!r}; use define:<stage>, building, done, parked, dropped or resume")
    cur = p["phase"]
    if target == "resume":
        if cur != "parked":
            raise Fail(f"cannot resume: project is {cur}, not parked")
        back = p.pop("parked_from", None) or {}
        p["phase"] = back.get("phase") if back.get("phase") in PHASES else "define"
    elif target in SIDE_PHASES:
        if cur in FINAL_PHASES:
            raise Fail(f"cannot move a {cur} project to {target}")
        if target == "parked":
            if cur == "parked":
                raise Fail("project is already parked")
            p["parked_from"] = {"phase": cur}
        else:
            p.pop("parked_from", None)
        p["phase"] = target
    else:
        if cur in FINAL_PHASES or cur == "parked":
            raise Fail(f"cannot move a {cur} project to {args.to}" + ("; resume it first" if cur == "parked" else ""))
        mod, entry = project_method(p)
        rep = define_report(p, mod, entry, save=False)
        if target == "define":
            stages = rep["stages"]
            if stage_t not in stages:
                raise Fail(f"unknown stage {stage_t!r} for method {mod['name']}; stages: {', '.join(stages)}")
            ci, ti = stages.index(rep["stage"]), stages.index(stage_t)
            if ti > ci + 1:
                raise Fail(f"cannot move from {rep['stage']} to {stage_t}: would skip {stages[ci + 1]}")
            to = stage_t
        elif target == "building":
            if not rep["ready"]:
                raise Fail(f"cannot start building: method {mod['name']} reports not ready: {not_ready_text(rep)}")
            to = "build"
        else:
            if cur != "building":
                raise Fail(f"cannot set done from {cur}; set building first")
            left = open_tasks(rep)
            if left:
                raise Fail(f"cannot set done: {len(left)} open task(s): " + ", ".join(t["id"] for t in left))
            if not rep["ready"]:
                raise Fail(f"cannot set done: method {mod['name']} reports not ready: {not_ready_text(rep)}")
            to = "done"
        res = define_gate(p, mod, entry, to, args.approved)
        if not res["ok"]:
            raise Fail(f"gate {args.to} failed: " + "; ".join(res["errors"]))
        if target == "define" and res["stage"] != stage_t:
            raise Fail(f"gate {args.to} did not move the stage (module stage is {res['stage']})"
                       + ("; " + "; ".join(res["warnings"]) if res["warnings"] else ""))
        p["phase"] = target
        define_report(p, mod, entry, save=False)
    p["updated"] = today()
    save_project(p)
    out({**p, "next": effective_next(p)})
    return 0


def cmd_check(args):
    p = find_project(args.name)
    to = args.to
    if args.stage:
        print("han: check --stage is deprecated; use check --to", file=sys.stderr)
        to = to or args.stage
    mod, entry = project_method(p)
    rep = define_report(p, mod, entry)
    if to:
        res = define_gate(p, mod, entry, to, False)
        save_project(p)
        ok, errors, warnings, stage = res["ok"], res["errors"], res["warnings"], res["stage"]
    else:
        g = rep["gate"]
        ok, errors, warnings, stage = g["ok"], g["errors"], g["warnings"], rep["stage"]
    out({"ok": ok, "to": to, "stage": stage, "errors": errors, "warnings": warnings,
         "open_items": rep["gate"]["open_items"], "open_tasks": len(open_tasks(rep))})
    return 0 if ok else 1


def read_actions(path):
    raw = read_json_file(path)
    actions = raw.get("actions") if isinstance(raw, dict) else raw
    if not isinstance(actions, list):
        raise Fail("--file must hold a JSON list of actions or an object with an `actions` list")
    return actions


def methods_summary():
    try:
        default = load_config().get("default_method", DEFAULT_METHOD)
    except Missing:
        default = DEFAULT_METHOD
    rows = []
    for m in load_modules():
        entry = next((s for s in m["manifest"]["slots"] if s["slot"] == "define"), None)
        if entry is None:
            continue
        rows.append({"name": m["name"], "version": m["version"], "summary": m["summary"], "builtin": bool(m.get("builtin")),
                     "disabled": bool(m.get("disabled")), "default": m["name"] == default, "lanes": entry["lanes"],
                     "default_lane": entry["default_lane"], "guides": method_guides(m, entry),
                     "kinds": entry["kinds"], "roots": entry.get("roots")})
    return rows


def cmd_define(args):
    if args.action == "methods":
        out(methods_summary())
        return 0
    if not args.name:
        raise Fail("--name is required", 2)
    p = find_project(args.name)
    mod, entry = project_method(p)
    if args.action == "guide":
        which = args.which or "idea"
        if which not in GUIDE_KEYS:
            raise Fail(f"--which must be one of {', '.join(GUIDE_KEYS)}", 2)
        path = method_guides(mod, entry)[which]
        out({"method": mod["name"], "which": which, "path": path, "docs_dir": str(docs_base_of(p) / "han"),
             "docs_base": str(docs_base_of(p)),
             "content": Path(path).read_text(encoding="utf-8") if path else None})
        return 0 if path else 1
    if args.action == "report":
        out({**define_report(p, mod, entry), "docs_dir": str(docs_base_of(p) / "han"),
             "docs_base": str(docs_base_of(p))})
        return 0
    if args.action == "gate":
        if not args.to:
            raise Fail("--to is required for define gate", 2)
        res = define_gate(p, mod, entry, args.to, args.approved)
        save_project(p)
        out(res)
        return 0 if res["ok"] else 1
    if not args.file:
        raise Fail("--file is required for define update", 2)
    actions = read_actions(args.file)
    errors = validate_contract("define-update/v1", {"contract": "define-update/v1", "project": str(Path(p["path"])), "actions": actions})
    if errors:
        raise Fail("invalid actions: " + "; ".join(errors[:3]))
    base = docs_base_of(p)
    rep = run_define(p["path"], mod, entry, "report", {"project": str(Path(p["path"]))}, base=base)
    core_owned = normalize_docs(rep)
    mine = [a for a in actions if core_owned and a["type"] == "decision"]
    theirs = [a for a in actions if not (core_owned and a["type"] == "decision")]
    if theirs:
        res = run_define(p["path"], mod, entry, "update", {"project": str(Path(p["path"])), "actions": theirs},
                         base=base)
    else:
        res = {"contract": "define-update-result/v1", "ok": True, "applied": 0, "errors": []}
    if mine and res["ok"]:
        path = core_decisions_file(base, p["name"], p.get("language", "en"))
        text = path.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + "\n".join(core_decision_text(a) for a in mine)
        path.write_text(text, encoding="utf-8")
        res = {**res, "applied": res["applied"] + len(mine)}
    if res["applied"]:
        define_report(p, mod, entry)
    out(res)
    return 0 if res["ok"] else 1


# ---- plugins ----

def plugin_stage_names():
    """Stages a plugin may target: the core's lifecycle steps plus the names the registered and built-in methods declare."""
    names = list(CORE_STAGES)
    try:
        for m in load_modules():
            for s in m["manifest"]["slots"]:
                if s.get("slot") == "define":
                    names += [n for n in s.get("plugin_stages", []) if n not in names]
    except Fail:
        pass
    return tuple(names)


def validate_plugin(e):
    if not isinstance(e, dict):
        raise Fail("plugin entry must be a JSON object")
    errs = []
    valid_name(e.get("name"), "plugin name")
    if not isinstance(e.get("command"), str) or not COMMAND_RE.match(e["command"]):
        errs.append(f"command must match {COMMAND_RE.pattern}")
    if not isinstance(e.get("summary"), str) or not e["summary"].strip():
        errs.append("summary is required")
    for key, allowed in (("stages", plugin_stage_names()), ("kinds", KINDS)):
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


# ---- platforms ----

DETECT_SKIP = {"node_modules", "build", ".git", ".gradle", "Pods", ".venv", "venv", "target", "dist", "DerivedData",
               ".dart_tool", "vendor"}
WEB_MARKERS = ("react", "vue", "svelte", "next", "vite", "angular", "astro")


def scan_files(root, max_depth=3):
    """Yield (depth, is_dir, path) for entries in folders up to max_depth levels below root, skipping DETECT_SKIP."""
    root = Path(root)
    for dirpath, dirnames, filenames in os.walk(root):
        depth = len(Path(dirpath).relative_to(root).parts)
        dirnames[:] = sorted(d for d in dirnames if d not in DETECT_SKIP)
        for d in list(dirnames):
            yield depth + 1, True, Path(dirpath) / d
            if d.endswith((".xcodeproj", ".xcworkspace")):
                dirnames.remove(d)
        for f in sorted(filenames):
            yield depth + 1, False, Path(dirpath) / f
        if depth >= max_depth:
            dirnames[:] = []


def read_text_safe(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def detect_platforms(project_path):
    found = set()
    entries = list(scan_files(project_path))
    go_main_cache = []

    def go_main():
        if not go_main_cache:
            go_main_cache.append(any(not isdir and p.suffix == ".go" and re.search(r"^package main\b", read_text_safe(p), re.M)
                                     for _, isdir, p in entries))
        return go_main_cache[0]

    for _, isdir, p in entries:
        name = p.name
        if isdir:
            if name.endswith((".xcodeproj", ".xcworkspace")):
                found.add("ios")
            continue
        if name == "AndroidManifest.xml":
            found.add("android")
        elif name in ("build.gradle", "build.gradle.kts"):
            if re.search(r"com\.android\.(application|library)", read_text_safe(p)):
                found.add("android")
        elif name == "Package.swift":
            if re.search(r"\.iOS\s*\(", read_text_safe(p)):
                found.add("ios")
        elif name == "package.json":
            try:
                pkg = json.loads(read_text_safe(p))
            except json.JSONDecodeError:
                continue
            deps = {}
            if isinstance(pkg, dict):
                for key in ("dependencies", "devDependencies", "peerDependencies"):
                    if isinstance(pkg.get(key), dict):
                        deps.update(pkg[key])
            if any(m in deps for m in WEB_MARKERS):
                found.add("web")
        elif name == "pyproject.toml":
            text = read_text_safe(p)
            found.add("cli" if re.search(r"^\[(project|tool\.poetry)\.scripts\]", text, re.M) else "library")
        elif name == "setup.py":
            text = read_text_safe(p)
            found.add("cli" if re.search(r"entry_points|console_scripts", text) else "library")
        elif name == "go.mod":
            found.add("cli" if go_main() else "library")
        elif name == "Cargo.toml":
            text = read_text_safe(p)
            has_bin = re.search(r"^\[\[bin\]\]", text, re.M) or (p.parent / "src" / "main.rs").is_file()
            found.add("cli" if has_bin else "library")
    return [x for x in PLATFORMS if x in found]


def set_project_fields(name, **fields):
    projects = load_projects()
    p = next((x for x in projects if x.get("name") == name), None)
    if p is None:
        raise Fail(f"unknown project {name!r}")
    p.update(fields)
    write_json(data_home() / "projects.json", projects)
    return p


def cmd_platforms(args):
    p = find_project(args.project)
    if args.set is not None:
        wanted = [x.strip() for x in args.set.split(",") if x.strip()]
        bad = [x for x in wanted if x not in PLATFORMS]
        if bad:
            raise Fail(f"unknown platform(s) {', '.join(bad)}; known: {', '.join(PLATFORMS)}")
        platforms = [x for x in PLATFORMS if x in wanted]
        set_project_fields(p["name"], platforms=platforms, platforms_manual=True)
        out({"project": p["name"], "platforms": platforms, "manual": True})
        return 0
    if p.get("platforms_manual"):
        out({"project": p["name"], "platforms": p.get("platforms", []), "manual": True})
        return 0
    platforms = detect_platforms(p["path"])
    set_project_fields(p["name"], platforms=platforms, platforms_manual=False)
    out({"project": p["name"], "platforms": platforms, "manual": False})
    return 0


# ---- contracts ----

def inside(path, base):
    try:
        p, b = os.path.realpath(path), os.path.realpath(base)
        return os.path.commonpath([p, b]) == b
    except ValueError:
        return False


def check_path(label, value, errors, out_dir=None, allow_null=False):
    if value is None and allow_null:
        return
    if not isinstance(value, str) or not os.path.isabs(value):
        errors.append(f"{label} must be an absolute path")
    elif out_dir and not inside(value, out_dir):
        errors.append(f"{label} must be inside out_dir")


def check_artifact(label, a, errors):
    if not isinstance(a, dict):
        errors.append(f"{label} must be an object")
        return
    if a.get("type") not in ARTIFACT_TYPES:
        errors.append(f"{label}.type must be one of {list(ARTIFACT_TYPES)}")
    elif a["type"] == "url":
        if not isinstance(a.get("path"), str) or not a["path"]:
            errors.append(f"{label}.path must be a non-empty string")
    else:
        check_path(f"{label}.path", a.get("path"), errors)
    if a.get("app_id") is not None and not isinstance(a.get("app_id"), str):
        errors.append(f"{label}.app_id must be a string or null")


def require_str(obj, key, errors, allow_null=False):
    v = obj.get(key)
    if v is None and allow_null:
        return
    if not isinstance(v, str):
        errors.append(f"{key} must be a string" + (" or null" if allow_null else ""))


def common_input(obj, errors):
    check_path("project", obj.get("project"), errors)
    check_path("out_dir", obj.get("out_dir"), errors)
    if obj.get("platform") not in PLATFORMS:
        errors.append(f"platform must be one of {list(PLATFORMS)}")


def rel_path_problem(value, project=None, must_exist=False):
    """Why `value` is not a relative path inside the project, or None."""
    if not isinstance(value, str) or not value:
        return "must be a non-empty relative path"
    if os.path.isabs(value) or ".." in Path(value).parts:
        return "must be a relative path inside the project"
    if project is not None:
        target = Path(project) / value
        if not inside(target, project):
            return "must stay inside the project"
        if must_exist and not target.exists():
            return "does not exist"
    return None


def str_list(obj, key, errors, label=None):
    v = obj.get(key)
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        errors.append(f"{label or key} must be a list of strings")
        return []
    return v


def is_count(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def validate_define_contract(name, obj, project=None):
    errors = []
    if name in ("define-scaffold/v1", "define-report-request/v1", "define-gate/v1", "define-update/v1"):
        check_path("project", obj.get("project"), errors)
        if obj.get("docs_base") is not None:
            check_path("docs_base", obj["docs_base"], errors)
    if name == "define-scaffold/v1":
        if not isinstance(obj.get("name"), str) or not NAME_RE.match(obj["name"]):
            errors.append(f"name must match {NAME_RE.pattern}")
        if obj.get("language") not in LANGS:
            errors.append(f"language must be one of {list(LANGS)}")
        if not isinstance(obj.get("lane"), str) or not obj["lane"]:
            errors.append("lane must be a non-empty string")
        if obj.get("kind") not in KINDS:
            errors.append(f"kind must be one of {list(KINDS)}")
        if "existing" in obj and not isinstance(obj["existing"], bool):
            errors.append("existing must be true or false")
        if "archives" in obj:
            for i, a in enumerate(str_list(obj, "archives", errors)):
                problem = rel_path_problem(a)
                if problem:
                    errors.append(f"archives[{i}] {problem}")
    elif name == "define-scaffold-result/v1":
        if obj.get("status") not in ("ok", "fail"):
            errors.append("status must be ok or fail")
        files = str_list(obj, "files", errors)
        for i, f in enumerate(files):
            problem = rel_path_problem(f, project, must_exist=obj.get("status") == "ok")
            if problem:
                errors.append(f"files[{i}] {problem}")
        for k in ("stage", "lane"):
            if not isinstance(obj.get(k), str) or (obj.get("status") == "ok" and not obj[k]):
                errors.append(f"{k} must be a non-empty string")
        require_str(obj, "summary", errors)
    elif name == "define-report/v1":
        validate_define_report(obj, errors, project)
    elif name == "define-gate/v1":
        if not isinstance(obj.get("to"), str) or not obj["to"]:
            errors.append("to must be a non-empty string")
        if not isinstance(obj.get("approved_by_user"), bool):
            errors.append("approved_by_user must be true or false")
    elif name == "define-gate-result/v1":
        if not isinstance(obj.get("ok"), bool):
            errors.append("ok must be true or false")
        errs = str_list(obj, "errors", errors)
        str_list(obj, "warnings", errors)
        if obj.get("ok") is False and not errs:
            errors.append("ok false needs at least one error")
        if not isinstance(obj.get("stage"), str) or not obj["stage"]:
            errors.append("stage must be a non-empty string")
    elif name == "define-update/v1":
        actions = obj.get("actions")
        if not isinstance(actions, list):
            errors.append("actions must be a list")
        else:
            for i, a in enumerate(actions):
                t = a.get("type") if isinstance(a, dict) else None
                if t not in UPDATE_TYPES:
                    errors.append(f"actions[{i}].type must be one of {list(UPDATE_TYPES)}")
                elif t in ("task_done", "task_reopen") and not (isinstance(a.get("id"), str) and a["id"]):
                    errors.append(f"actions[{i}].id must be a non-empty string")
                elif t == "decision" and not (isinstance(a.get("text"), str) and a["text"].strip()):
                    errors.append(f"actions[{i}].text must be a non-empty string")
                elif t == "note":
                    problem = rel_path_problem(a.get("doc"))
                    if problem:
                        errors.append(f"actions[{i}].doc {problem}")
                    if not isinstance(a.get("text"), str) or not a["text"].strip():
                        errors.append(f"actions[{i}].text must be a non-empty string")
    elif name == "define-update-result/v1":
        if not isinstance(obj.get("ok"), bool):
            errors.append("ok must be true or false")
        if not is_count(obj.get("applied")):
            errors.append("applied must be a number >= 0")
        errs = str_list(obj, "errors", errors)
        if obj.get("ok") is False and not errs:
            errors.append("ok false needs at least one error")
    return errors


def validate_define_report(obj, errors, project=None):
    for k in ("method", "stage", "lane", "status_line"):
        if not isinstance(obj.get(k), str) or not obj[k]:
            errors.append(f"{k} must be a non-empty string")
    stages = obj.get("stages")
    if not isinstance(stages, list) or not stages or not all(isinstance(s, str) and s for s in stages):
        errors.append("stages must be a non-empty list of strings")
    elif obj.get("stage") not in stages:
        errors.append("stage must be one of stages")
    if not isinstance(obj.get("ready"), bool):
        errors.append("ready must be true or false")
    gate = obj.get("gate")
    if not isinstance(gate, dict):
        errors.append("gate must be an object")
        gate = {}
    else:
        if not isinstance(gate.get("ok"), bool):
            errors.append("gate.ok must be true or false")
        for k in ("errors", "warnings"):
            if not isinstance(gate.get(k), list) or not all(isinstance(x, str) for x in gate[k]):
                errors.append(f"gate.{k} must be a list of strings")
        if not is_count(gate.get("open_items")):
            errors.append("gate.open_items must be a number >= 0")
    reqs = obj.get("requirements")
    if not isinstance(reqs, list):
        errors.append("requirements must be a list")
        reqs = []
    seen = set()
    for i, r in enumerate(reqs):
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) or not r["id"] or not isinstance(r.get("title"), str):
            errors.append(f"requirements[{i}] needs a string id and title")
            continue
        if r["id"] in seen:
            errors.append(f"requirements[{i}]: duplicate id {r['id']}")
        seen.add(r["id"])
        acc = r.get("acceptance")
        if not isinstance(acc, list) or not acc:
            errors.append(f"requirements[{i}].acceptance must be a non-empty list")
            continue
        for j, a in enumerate(acc):
            if not isinstance(a, dict) or not isinstance(a.get("id"), str) or not a["id"] or not isinstance(a.get("text"), str):
                errors.append(f"requirements[{i}].acceptance[{j}] needs a string id and text")
    if obj.get("ready") is True and not reqs:
        errors.append("ready needs at least one requirement")
    if obj.get("ready") is True and gate.get("ok") is False:
        errors.append("ready cannot be true while gate.ok is false")
    tasks = obj.get("tasks")
    if not isinstance(tasks, list):
        errors.append("tasks must be a list")
        tasks = []
    seen = set()
    for i, t in enumerate(tasks):
        if not isinstance(t, dict) or not isinstance(t.get("id"), str) or not t["id"] or not isinstance(t.get("text"), str):
            errors.append(f"tasks[{i}] needs a string id and text")
            continue
        if t["id"] in seen:
            errors.append(f"tasks[{i}]: duplicate id {t['id']}")
        seen.add(t["id"])
        for k in ("parallel", "done"):
            if not isinstance(t.get(k), bool):
                errors.append(f"tasks[{i}].{k} must be true or false")
        for k in ("refs", "owns"):
            if not isinstance(t.get(k), list) or not all(isinstance(x, str) for x in t[k]):
                errors.append(f"tasks[{i}].{k} must be a list of strings")
    docs = obj.get("docs")
    if not isinstance(docs, dict):
        errors.append("docs must be an object")
    else:
        for k in ("how", "decisions"):
            if docs.get(k) is not None:
                problem = rel_path_problem(docs.get(k), project)
                if problem:
                    errors.append(f"docs.{k} {problem}")
        for key in ("all", "context"):
            paths = docs.get(key)
            if key == "context" and paths is None:
                continue
            if not isinstance(paths, list):
                errors.append(f"docs.{key} must be a list of relative paths")
            else:
                for i, d in enumerate(paths):
                    problem = rel_path_problem(d, project)
                    if problem:
                        errors.append(f"docs.{key}[{i}] {problem}")
    nxt = obj.get("next")
    if nxt is not None:
        if not isinstance(nxt, dict) or not isinstance(nxt.get("text"), str) or \
                (nxt.get("command") is not None and not isinstance(nxt.get("command"), str)):
            errors.append("next must be null or {text, command|null}")


def validate_contract(name, obj, out_dir=None, project=None):
    if name not in CONTRACTS:
        raise Fail(f"unknown contract {name!r}; known: {', '.join(CONTRACTS)}")
    errors = []
    if not isinstance(obj, dict):
        return ["contract file must be a JSON object"]
    if obj.get("contract") != name:
        errors.append(f"contract must be {name!r}")
    if name.startswith("define-"):
        return errors + validate_define_contract(name, obj, project)
    if name == "compile-input/v1":
        common_input(obj, errors)
        require_str(obj, "variant", errors, allow_null=True)
    elif name == "compile-report/v1":
        if obj.get("status") not in COMPILE_STATUSES:
            errors.append(f"status must be one of {list(COMPILE_STATUSES)}")
        if obj.get("platform") not in PLATFORMS:
            errors.append(f"platform must be one of {list(PLATFORMS)}")
        arts = obj.get("artifacts")
        if not isinstance(arts, list):
            errors.append("artifacts must be a list")
        else:
            for i, a in enumerate(arts):
                check_artifact(f"artifacts[{i}]", a, errors)
            if obj.get("status") == "ok" and not arts:
                errors.append("status ok needs at least one artifact")
        if "log" in obj:
            check_path("log", obj["log"], errors, out_dir, allow_null=True)
        require_str(obj, "summary", errors)
    elif name == "verify-input/v1":
        common_input(obj, errors)
        arts = obj.get("artifacts")
        if not isinstance(arts, list):
            errors.append("artifacts must be a list")
        else:
            for i, a in enumerate(arts):
                check_artifact(f"artifacts[{i}]", a, errors)
        launch = obj.get("launch")
        if not isinstance(launch, dict):
            errors.append("launch must be an object")
        else:
            for k in ("activity", "deeplink"):
                if launch.get(k) is not None and not isinstance(launch.get(k), str):
                    errors.append(f"launch.{k} must be a string or null")
        s = obj.get("settle_s")
        if isinstance(s, bool) or not isinstance(s, (int, float)) or s < 0:
            errors.append("settle_s must be a number >= 0")
    else:
        if obj.get("status") not in VERIFY_STATUSES:
            errors.append(f"status must be one of {list(VERIFY_STATUSES)}")
        if obj.get("platform") not in PLATFORMS:
            errors.append(f"platform must be one of {list(PLATFORMS)}")
        dev = obj.get("device")
        if dev is not None:
            if not isinstance(dev, dict):
                errors.append("device must be an object or null")
            else:
                for k in ("id", "name", "os_version"):
                    if k in dev and dev[k] is not None and not isinstance(dev[k], str):
                        errors.append(f"device.{k} must be a string")
        steps = obj.get("steps")
        if not isinstance(steps, list):
            errors.append("steps must be a list")
        else:
            for i, s in enumerate(steps):
                if not isinstance(s, dict) or not isinstance(s.get("name"), str) or s.get("status") not in STEP_STATUSES:
                    errors.append(f"steps[{i}] needs a string name and status in {list(STEP_STATUSES)}")
                    continue
                if "detail" in s and not isinstance(s["detail"], str):
                    errors.append(f"steps[{i}].detail must be a string")
                d = s.get("duration_s")
                if "duration_s" in s and (isinstance(d, bool) or not isinstance(d, (int, float)) or d < 0):
                    errors.append(f"steps[{i}].duration_s must be a number >= 0")
        shots = obj.get("screenshots", [])
        if not isinstance(shots, list):
            errors.append("screenshots must be a list")
        else:
            for i, s in enumerate(shots):
                check_path(f"screenshots[{i}]", s, errors, out_dir)
        crashes = obj.get("crashes", [])
        if not isinstance(crashes, list):
            errors.append("crashes must be a list")
        else:
            for i, c in enumerate(crashes):
                if not isinstance(c, dict) or not all(isinstance(c.get(k), str) for k in ("type", "process", "summary")):
                    errors.append(f"crashes[{i}] needs string type, process and summary")
        if obj.get("status") == "pass" and isinstance(steps, list) and isinstance(crashes, list):
            if not steps:
                errors.append("status pass needs at least one step")
            if crashes:
                errors.append("status pass cannot have crashes")
            bad = [x.get("name") for x in steps if isinstance(x, dict) and x.get("status") in ("fail", "blocked")]
            if bad:
                errors.append(f"status pass cannot have failed or blocked steps ({', '.join(map(str, bad))})")
        if "log" in obj:
            check_path("log", obj["log"], errors, out_dir, allow_null=True)
        require_str(obj, "summary", errors)
    return errors


def cmd_contract(args):
    obj = read_json_file(args.file)
    errors = validate_contract(args.contract, obj)
    out({"ok": not errors, "contract": args.contract, "errors": errors})
    return 0 if not errors else 1


def read_json_file(path):
    try:
        return json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except OSError as e:
        raise Fail(f"cannot read {path}: {e}")
    except json.JSONDecodeError as e:
        raise Fail(f"{path} is not valid JSON: {e}")


# ---- modules: manifest and registry ----

PLACEHOLDER_RE = re.compile(r"\$?\{[^{}]*\}")
ALLOWED_PLACEHOLDERS = ("${MODULE_ROOT}", "{input}", "{output}")
DEFINE_PLACEHOLDERS = ALLOWED_PLACEHOLDERS + ("{action}", "{project}")
TOKEN_RE = re.compile(r"\$\{MODULE_ROOT\}|\{input\}|\{output\}|\{action\}|\{project\}")
MODULE_ROOT_PREFIX = "${MODULE_ROOT}/"
BARE_CMD_RE = re.compile(r"^[A-Za-z0-9_.+-]+$")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$")
DEFAULT_TIMEOUT_S = 1800
DEFINE_TIMEOUT_S = 60
DEFAULT_LANE = "standard"
GUIDE_KEYS = ("idea", "define", "build")
MANIFEST_KEYS = {"schema", "name", "version", "summary", "slots"}
SLOT_KEYS = {"slot", "platforms", "os", "requires", "entry", "timeout_s", "auto", "cost", "kinds", "roots"}
DEFINE_KEYS = {"guides", "lanes", "default_lane", "plugin_stages", "docs_base"}
ENTRY_KEYS = {"type", "argv"}
REQUIRE_KEYS = {"bin", "sdk_subdir", "hint"}


def unknown_keys(obj, allowed, label=""):
    extra = sorted(k for k in obj if k not in allowed)
    return [f"{label}unknown key {k!r}" for k in extra]


def validate_manifest(m):
    errors = []
    if not isinstance(m, dict):
        return ["manifest must be a JSON object"]
    errors.extend(unknown_keys(m, MANIFEST_KEYS))
    if m.get("schema") != 1:
        errors.append("schema must be 1")
    if not isinstance(m.get("name"), str) or not NAME_RE.match(m["name"]):
        errors.append(f"name must match {NAME_RE.pattern}")
    if not isinstance(m.get("version"), str) or not SEMVER_RE.match(m["version"]):
        errors.append("version must be semver (e.g. 0.1.0)")
    if not isinstance(m.get("summary"), str) or not m["summary"].strip():
        errors.append("summary is required")
    slots = m.get("slots")
    if not isinstance(slots, list) or not slots:
        errors.append("slots must be a non-empty list")
        return errors
    seen = {}
    define_at = []
    for i, s in enumerate(slots):
        errors.extend(f"slots[{i}]: {e}" for e in validate_slot_entry(s))
        if isinstance(s, dict) and s.get("slot") == "define":
            define_at.append(i)
            if len(define_at) > 1:
                errors.append(f"slots[{i}]: slot define is already declared by slots[{define_at[0]}]")
        if isinstance(s, dict) and isinstance(s.get("platforms"), list) and isinstance(s.get("slot"), str):
            for plat in s["platforms"]:
                if not isinstance(plat, str):
                    continue
                if (s["slot"], plat) in seen:
                    errors.append(f"slots[{i}]: slot {s['slot']} platform {plat} is already declared by slots[{seen[(s['slot'], plat)]}]")
                else:
                    seen[(s["slot"], plat)] = i
    return errors


def str_list_within(v, allowed):
    return isinstance(v, list) and v and all(isinstance(x, str) and x in allowed for x in v)


def check_argv0(a0):
    if a0.startswith(MODULE_ROOT_PREFIX):
        rest = a0[len(MODULE_ROOT_PREFIX):]
        if not rest or ".." in rest.split("/") or "{" in rest or "$" in rest:
            return "entry.argv[0] under ${MODULE_ROOT}/ must be a plain path without '..' or placeholders"
        return None
    if not BARE_CMD_RE.match(a0):
        return "entry.argv[0] must be a bare command name (no '/') or start with ${MODULE_ROOT}/"
    return None


def validate_define_keys(s):
    errors = []
    guides = s.get("guides")
    if not isinstance(guides, dict) or not isinstance(guides.get("idea"), str):
        errors.append("guides must be an object with at least an `idea` guide path")
    else:
        errors.extend(unknown_keys(guides, set(GUIDE_KEYS), "guides: "))
        for k, v in guides.items():
            if k not in GUIDE_KEYS:
                continue
            if not isinstance(v, str) or not v.startswith(MODULE_ROOT_PREFIX):
                errors.append(f"guides.{k} must start with ${{MODULE_ROOT}}/")
                continue
            rest = v[len(MODULE_ROOT_PREFIX):]
            if not rest or ".." in rest.split("/") or "{" in rest or "$" in rest:
                errors.append(f"guides.{k} must be a plain path inside the module root")
    if "docs_base" in s and not isinstance(s["docs_base"], bool):
        errors.append("docs_base must be true or false")
    ps = s.get("plugin_stages", [])
    if not (isinstance(ps, list) and all(isinstance(x, str) and NAME_RE.match(x) for x in ps) and len(set(ps)) == len(ps)):
        errors.append("plugin_stages must be a list of unique stage names")
    lanes = s.get("lanes", [DEFAULT_LANE])
    if not (isinstance(lanes, list) and lanes and all(isinstance(x, str) and NAME_RE.match(x) for x in lanes)
            and len(set(lanes)) == len(lanes)):
        errors.append("lanes must be a non-empty list of unique lane names")
        lanes = []
    dl = s.get("default_lane", lanes[0] if lanes else None)
    if lanes and dl not in lanes:
        errors.append("default_lane must be one of lanes")
    return errors


def guide_problems(manifest, root):
    """Guide files that are missing or outside the module root (checked against the real folder)."""
    problems = []
    root = Path(root)
    for s in manifest.get("slots", []):
        if s.get("slot") != "define":
            continue
        for k, v in (s.get("guides") or {}).items():
            path = root / v[len(MODULE_ROOT_PREFIX):]
            if not path.is_file():
                problems.append(f"guide {k}: {path} not found")
            elif not inside(path, root):
                problems.append(f"guide {k}: {path} resolves outside the module root")
    return problems


def validate_slot_entry(s):
    errors = []
    if not isinstance(s, dict):
        return ["must be an object"]
    is_define = s.get("slot") == "define"
    errors.extend(unknown_keys(s, SLOT_KEYS | DEFINE_KEYS if is_define else SLOT_KEYS))
    if s.get("slot") not in SLOTS:
        errors.append(f"slot must be one of {list(SLOTS)}")
    if is_define:
        if "platforms" in s:
            errors.append("platforms must be absent for the define slot (it is platform-independent)")
        errors.extend(validate_define_keys(s))
    elif not str_list_within(s.get("platforms"), PLATFORMS):
        errors.append(f"platforms must be a non-empty list within {list(PLATFORMS)}")
    if "os" in s and not str_list_within(s["os"], OSES):
        errors.append(f"os must be a non-empty list within {list(OSES)}")
    if "kinds" in s and not str_list_within(s["kinds"], KINDS):
        errors.append(f"kinds must be a non-empty list within {list(KINDS)}")
    if "roots" in s:
        r = s["roots"]
        if not (isinstance(r, list) and r and all(isinstance(x, str) and NAME_RE.match(x) for x in r)):
            errors.append("roots must be a non-empty list of root ids")
    reqs = s.get("requires", [])
    if not isinstance(reqs, list):
        errors.append("requires must be a list")
    else:
        for j, r in enumerate(reqs):
            if not isinstance(r, dict) or not isinstance(r.get("bin"), str) or not r["bin"] or "/" in r["bin"]:
                errors.append(f"requires[{j}].bin must be a plain executable name")
                continue
            errors.extend(unknown_keys(r, REQUIRE_KEYS, f"requires[{j}]: "))
            sub = r.get("sdk_subdir")
            if sub is not None and (not isinstance(sub, str) or not sub or os.path.isabs(sub) or ".." in Path(sub).parts):
                errors.append(f"requires[{j}].sdk_subdir must be a relative path without '..'")
            if "hint" in r and not isinstance(r["hint"], str):
                errors.append(f"requires[{j}].hint must be a string")
    entry = s.get("entry")
    if not isinstance(entry, dict) or entry.get("type") != "cli":
        errors.append("entry.type must be 'cli'")
    else:
        errors.extend(unknown_keys(entry, ENTRY_KEYS, "entry: "))
        argv = entry.get("argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            errors.append("entry.argv must be a non-empty list of strings")
        else:
            problem = check_argv0(argv[0])
            if problem:
                errors.append(problem)
            for a in argv:
                for tok in PLACEHOLDER_RE.findall(a):
                    if tok not in (DEFINE_PLACEHOLDERS if is_define else ALLOWED_PLACEHOLDERS):
                        errors.append(f"entry.argv has unknown placeholder {tok}")
    t = s.get("timeout_s", DEFINE_TIMEOUT_S if is_define else DEFAULT_TIMEOUT_S)
    if isinstance(t, bool) or not isinstance(t, int) or t <= 0:
        errors.append("timeout_s must be a positive integer")
    if "auto" in s and not isinstance(s["auto"], bool):
        errors.append("auto must be true or false")
    if "cost" in s and s["cost"] not in COSTS:
        errors.append(f"cost must be one of {list(COSTS)}")
    return errors


def with_defaults(m):
    """Return a copy of a valid manifest with defaults filled in. `${MODULE_ROOT}` stays; it is resolved at run time."""
    m = json.loads(json.dumps(m))
    for s in m["slots"]:
        s.setdefault("requires", [])
        s.setdefault("timeout_s", DEFINE_TIMEOUT_S if s["slot"] == "define" else DEFAULT_TIMEOUT_S)
        if s["slot"] == "define":
            s.setdefault("lanes", [DEFAULT_LANE])
            s.setdefault("default_lane", s["lanes"][0])
            s.setdefault("plugin_stages", [])
            s.setdefault("docs_base", False)
        s.setdefault("auto", False)
        s.setdefault("cost", "medium")
        s.setdefault("kinds", list(KINDS))
    return m


def substitute(argv, values):
    """Single-pass placeholder substitution: replaced text is never scanned again."""
    return [TOKEN_RE.sub(lambda mt: values[mt.group(0)], a) for a in argv]


def validate_registry_entry(e):
    if not isinstance(e, dict):
        return ["must be an object"]
    errors = []
    if not isinstance(e.get("name"), str) or not NAME_RE.match(e["name"]):
        errors.append("name must be a valid module name")
    for k in ("version", "summary", "root"):
        if not isinstance(e.get(k), str):
            errors.append(f"{k} must be a string")
    if "plugin" in e and (not isinstance(e["plugin"], str) or not PLUGIN_ID_RE.match(e["plugin"])):
        errors.append("plugin must be <name>@<marketplace>")
    if not isinstance(e.get("manifest"), dict):
        errors.append("manifest must be an object")
    else:
        errors.extend(validate_manifest(e["manifest"]))
        if e["manifest"].get("name") != e.get("name"):
            errors.append("manifest name differs from entry name")
    return errors


def disabled_modules():
    try:
        return set(load_config().get("disabled_modules") or [])
    except Missing:
        return set()


def builtin_modules():
    """Modules shipped under <plugin root>/modules/*/han-module.json, validated on every load."""
    base = Path(BUILTIN_MODULES_DIR)
    rows = []
    if not base.is_dir():
        return rows
    disabled = disabled_modules()
    for d in sorted(base.iterdir()):
        manifest_path = d / "han-module.json"
        if not manifest_path.is_file():
            continue
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise Fail(f"built-in module {d.name}: {manifest_path} is unreadable: {e}", 2)
        errors = validate_manifest(raw)
        if not errors:
            errors = guide_problems(raw, d)
        if errors:
            raise Fail(f"built-in module {d.name} is invalid: {'; '.join(errors[:3])}", 2)
        manifest = with_defaults(raw)
        if any(r["name"] == manifest["name"] for r in rows):
            raise Fail(f"built-in module name {manifest['name']!r} is declared twice", 2)
        rows.append({"name": manifest["name"], "version": manifest["version"], "summary": manifest["summary"],
                     "root": str(d.resolve()), "manifest": manifest, "added": None, "builtin": True,
                     "disabled": manifest["name"] in disabled})
    return rows


PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*@[a-z0-9][a-z0-9._-]*$")
MODULE_CATEGORY = "han-module"


def claude_dir():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser()


def read_json_loose(path):
    """Parsed JSON or None for a missing, unreadable or invalid file."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def installed_plugin_entries():
    """{plugin id: preferred install record} from installed_plugins.json; odd shapes are skipped."""
    data = read_json_loose(claude_dir() / "plugins" / "installed_plugins.json")
    plugins = data.get("plugins") if isinstance(data, dict) else None
    found = {}
    if not isinstance(plugins, dict):
        return found
    for pid, recs in plugins.items():
        if not isinstance(pid, str) or not isinstance(recs, list):
            continue
        recs = [r for r in recs if isinstance(r, dict) and isinstance(r.get("installPath"), str) and r["installPath"]]
        if not recs:
            continue
        found[pid] = next((r for r in recs if r.get("scope") == "user"), recs[0])
    return found


def resolve_plugin(plugin_id):
    """(install path, version or None) of an installed plugin, or (None, reason)."""
    rec = installed_plugin_entries().get(plugin_id)
    if rec is None:
        return None, f"plugin {plugin_id} is not installed (run `claude plugin install {plugin_id}`)"
    version = rec.get("version") if isinstance(rec.get("version"), str) else None
    return Path(rec["installPath"]).expanduser(), version


def read_plugin_module(root):
    """(raw manifest, None) for a valid han-module.json at root, else (None, reason)."""
    manifest_path = Path(root) / "han-module.json"
    if not manifest_path.is_file():
        return None, f"{manifest_path} not found"
    raw = read_json_loose(manifest_path)
    if raw is None:
        return None, f"{manifest_path} is unreadable or not valid JSON"
    errors = validate_manifest(raw)
    if errors:
        return None, f"invalid module manifest: {'; '.join(errors[:3])}"
    problems = guide_problems(raw, Path(root))
    if problems:
        return None, f"invalid module: {'; '.join(problems[:3])}"
    return raw, None


def plugin_stale_reason(pid, why):
    return f"plugin {pid}: {why}; run `claude plugin install {pid}` and `/han:modules add {pid}`"


def refresh_plugin_entry(e):
    """(entry, stale reason or None, changed): follows the installed plugin's current install path."""
    pid = e["plugin"]
    root, version = resolve_plugin(pid)
    if root is None:
        return e, plugin_stale_reason(pid, version), False
    raw, err = read_plugin_module(root)
    if err:
        return e, plugin_stale_reason(pid, err), False
    manifest = with_defaults(raw)
    if manifest["name"] != e.get("name"):
        return e, plugin_stale_reason(pid, f"module name is now {manifest['name']!r}, registered as {e.get('name')!r}"), False
    new_root = str(root.resolve())
    if new_root == e.get("root") and manifest == e.get("manifest"):
        return e, None, False
    fresh = dict(e, root=new_root, version=manifest["version"], summary=manifest["summary"],
                 manifest=manifest, refreshed=today())
    return fresh, None, True


def load_modules(strict=True):
    """User-registered modules (modules.json) plus, when strict, the built-ins."""
    try:
        data = read_json(data_home() / "modules.json")
    except Missing:
        data = []
    if not isinstance(data, list):
        raise Fail("modules.json must be a list", 2)
    for i, e in enumerate(data):
        errors = validate_registry_entry(e) if strict else ([] if isinstance(e, dict) else ["must be an object"])
        if errors:
            label = e.get("name") if isinstance(e, dict) and isinstance(e.get("name"), str) else f"#{i}"
            raise Fail(f"modules.json entry {label} is invalid: {'; '.join(errors[:3])}; "
                       "run `module remove --name NAME` and `module add --path DIR` again", 2)
    if not strict:
        return data
    refreshed, changed = [], False
    for e in data:
        if e.get("plugin"):
            fresh, stale, did = refresh_plugin_entry(e)
            changed = changed or did
            e = dict(fresh, _plugin_stale=stale) if stale else fresh
        refreshed.append(e)
    if changed:
        write_json(data_home() / "modules.json", [{k: v for k, v in e.items() if k != "_plugin_stale"} for e in refreshed])
    data = refreshed
    builtins = builtin_modules()
    clash = next((e["name"] for e in data if any(b["name"] == e.get("name") for b in builtins)), None)
    if clash:
        raise Fail(f"modules.json entry {clash} clashes with the built-in module of the same name; "
                   f"run `module remove --name {clash}`", 2)
    return data + builtins


def current_os():
    return {"win32": "windows"}.get(sys.platform, sys.platform)


def find_requirement(req):
    found = shutil.which(req["bin"])
    if found:
        return found
    sub = req.get("sdk_subdir")
    if not sub:
        return None
    bases = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")]
    if sys.platform == "darwin":
        bases.append(str(Path("~/Library/Android/sdk").expanduser()))
    for base in bases:
        if base:
            found = shutil.which(req["bin"], path=str(Path(base) / sub))
            if found:
                return found
    return None


def missing_requirements(entry):
    missing = []
    for r in entry.get("requires") or []:
        if find_requirement(r) is None:
            missing.append({"bin": r["bin"], "hint": r.get("hint")})
    return missing


def missing_reason(m):
    return f"missing requirement: {m['bin']}" + (f" ({m['hint']})" if m.get("hint") else "")


def stale_reason(m):
    """Why the stored registration no longer matches the module on disk, or None."""
    if m.get("builtin"):
        return None
    if m.get("_plugin_stale"):
        return m["_plugin_stale"]
    root = Path(m["root"])
    if not root.is_dir():
        return f"module root {root} is missing"
    manifest_path = root / "han-module.json"
    if not manifest_path.is_file():
        return f"{manifest_path} is missing"
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return f"{manifest_path} is unreadable: {e}"
    errors = validate_manifest(raw)
    if errors:
        return f"{manifest_path} is invalid: {'; '.join(errors[:2])}"
    if with_defaults(raw) != m["manifest"]:
        return "han-module.json changed since `module add`"
    return None


def stale_blocker(reason):
    if reason.startswith("plugin "):
        return f"stale module: {reason}"
    return f"stale module: {reason}; re-run `module add --path <module root>`"


def slot_summary(entry, stale=None):
    missing = missing_requirements(entry)
    os_ok = not entry.get("os") or current_os() in entry["os"]
    notes = [missing_reason(m) for m in missing]
    if stale:
        notes.insert(0, stale_blocker(stale))
    row = {"slot": entry["slot"], "platforms": entry.get("platforms", []), "auto": entry["auto"], "cost": entry["cost"],
           "available": os_ok and not missing and not stale, "os_supported": os_ok, "missing": notes}
    if entry["slot"] == "define":
        row.update(lanes=entry["lanes"], default_lane=entry["default_lane"])
    return row


def get_module(name, strict=True):
    valid_name(name, "module name")
    m = next((x for x in load_modules(strict) if x.get("name") == name), None)
    if m is None:
        raise Fail(f"unknown module {name!r}")
    return m


def cmd_module_add(args):
    plugin = args.plugin
    if plugin:
        if not PLUGIN_ID_RE.match(plugin):
            raise Fail(f"invalid plugin id {plugin!r}: must be <name>@<marketplace>", 2)
        root, version = resolve_plugin(plugin)
        if root is None:
            raise Fail(version, 2)
        raw, err = read_plugin_module(root)
        if err:
            raise Fail(f"{err}; plugin {plugin} is not a Han module (or `claude plugin install {plugin}` again)", 2)
        root = root.resolve()
    else:
        root = Path(args.path).expanduser().resolve()
        manifest_path = root / "han-module.json"
        if not manifest_path.is_file():
            raise Fail(f"{manifest_path} not found")
        raw = read_json_file(manifest_path)
        errors = validate_manifest(raw)
        if errors:
            raise Fail("invalid module manifest: " + "; ".join(errors))
        problems = guide_problems(raw, root)
        if problems:
            raise Fail("invalid module: " + "; ".join(problems))
    manifest = with_defaults(raw)
    if any(b["name"] == manifest["name"] for b in builtin_modules()):
        raise Fail(f"{manifest['name']!r} is the name of a built-in module; pick another name")
    mods = load_modules(strict=False)
    replaced = any(x.get("name") == manifest["name"] for x in mods)
    entry = {"name": manifest["name"], "version": manifest["version"], "summary": manifest["summary"],
             "root": str(root), "manifest": manifest, "added": today()}
    if plugin:
        entry["plugin"] = plugin
    write_json(data_home() / "modules.json", [x for x in mods if x.get("name") != manifest["name"]] + [entry])
    out({"name": entry["name"], "version": entry["version"], "root": entry["root"], "replaced": replaced,
         **({"plugin": plugin} if plugin else {}), "slots": [slot_summary(s) for s in manifest["slots"]]})
    return 0


def cmd_module_discover(args):
    installed_all = installed_plugin_entries()
    entries = [e for e in load_modules(strict=False) if isinstance(e, dict)]
    registered = {e["plugin"] for e in entries if isinstance(e.get("plugin"), str)}
    by_path = {e.get("name") for e in entries if not e.get("plugin") and not e.get("builtin")}
    installed = []
    for pid in sorted(installed_all):
        rec = installed_all[pid]
        root = Path(rec["installPath"]).expanduser()
        if not (root / "han-module.json").is_file():
            continue
        raw = read_json_loose(root / "han-module.json")
        version = rec.get("version") if isinstance(rec.get("version"), str) else (
            raw.get("version") if isinstance(raw, dict) and isinstance(raw.get("version"), str) else None)
        row = {"id": pid, "version": version, "registered": pid in registered,
               "add": f"/han:modules add --plugin {pid}"}
        name = raw.get("name") if isinstance(raw, dict) else None
        if not row["registered"] and name in by_path:
            # same module registered from a folder: re-adding by id switches it to follow plugin updates
            row["registered_by_path"] = True
        installed.append(row)
    available = []
    market_dir = claude_dir() / "plugins" / "marketplaces"
    try:
        markets = sorted(d for d in market_dir.iterdir() if d.is_dir())
    except OSError:
        markets = []
    for d in markets:
        data = read_json_loose(d / ".claude-plugin" / "marketplace.json")
        plugins = data.get("plugins") if isinstance(data, dict) else None
        if not isinstance(plugins, list):
            continue
        for p in plugins:
            if not isinstance(p, dict) or not isinstance(p.get("name"), str):
                continue
            kw = p.get("keywords")
            if p.get("category") != MODULE_CATEGORY and not (isinstance(kw, list) and MODULE_CATEGORY in kw):
                continue
            pid = f"{p['name']}@{d.name}"
            if pid in installed_all or not PLUGIN_ID_RE.match(pid):
                continue
            desc = p.get("description")
            available.append({"id": pid, "description": desc if isinstance(desc, str) else "",
                              "install": f"claude plugin install {pid} --scope user"})
    out({"installed": installed, "available": available})
    return 0


def cmd_module_list(args):
    rows = []
    for m in load_modules():
        stale = stale_reason(m)
        rows.append({"name": m["name"], "version": m["version"], "summary": m["summary"], "root": m["root"],
                     "stale": stale is not None, "stale_reason": stale,
                     "builtin": bool(m.get("builtin")), "disabled": bool(m.get("disabled")),
                     "slots": [slot_summary(s, stale) for s in m["manifest"]["slots"]]})
    out(rows)
    return 0


def cmd_module_set_enabled(args):
    valid_name(args.name, "module name")
    if not any(b["name"] == args.name for b in builtin_modules()):
        raise Fail(f"{args.name!r} is not a built-in module; only built-ins can be disabled "
                   "(use `module remove` for registered modules)")
    cfg = load_config()
    if args.action == "disable" and cfg.get("default_method", DEFAULT_METHOD) == args.name:
        raise Fail(f"{args.name!r} is the default method; change it first with `config set default_method <name>`")
    names = [n for n in cfg.get("disabled_modules", []) if n != args.name]
    if args.action == "disable":
        names.append(args.name)
    cfg["disabled_modules"] = names
    write_json(data_home() / "config.json", cfg)
    out({"ok": True, "name": args.name, "disabled": args.action == "disable"})
    return 0


def cmd_module_remove(args):
    valid_name(args.name, "module name")
    registered = any(x.get("name") == args.name for x in load_modules(strict=False))
    if not registered and any(b["name"] == args.name for b in builtin_modules()):
        raise Fail(f"{args.name!r} is a built-in module and cannot be removed; use `module disable --name {args.name}`")
    get_module(args.name, strict=False)
    write_json(data_home() / "modules.json", [x for x in load_modules(strict=False) if x.get("name") != args.name])
    out({"ok": True, "removed": args.name})
    return 0


def cmd_module_check(args):
    m = get_module(args.name)
    manifest_path = Path(m["root"]) / "han-module.json"
    errors, slots = [], []
    stale = stale_reason(m)
    if not manifest_path.is_file():
        errors.append(f"{manifest_path} not found")
    else:
        raw = read_json_file(manifest_path)
        errors = validate_manifest(raw)
        if not errors:
            slots = [slot_summary(s, stale) for s in with_defaults(raw)["slots"]]
    if not errors:
        errors.extend(guide_problems(raw, m["root"]))
    if stale and not errors:
        errors.append(stale_blocker(stale))
    res = {"name": m["name"], "valid": not errors, "errors": errors, "stale": stale is not None, "stale_reason": stale,
           "slots": slots}
    ok = not errors
    if args.report:
        if args.slot not in SLOT_CONTRACTS:
            raise Fail(f"slot {args.slot!r} has no contract; known: {', '.join(SLOT_CONTRACTS)}")
        rerrors = validate_contract(SLOT_CONTRACTS[args.slot][1], read_json_file(args.report))
        res["report"] = {"slot": args.slot, "contract": SLOT_CONTRACTS[args.slot][1], "ok": not rerrors, "errors": rerrors}
        ok = ok and not rerrors
    out(res)
    return 0 if ok else 1


# ---- modules: selection ----

def project_platforms(p):
    return [x for x in p.get("platforms", []) if x in PLATFORMS]


def evaluate_selection(p, slot):
    if slot not in SLOTS:
        raise Fail(f"unknown slot {slot!r}; known: {', '.join(SLOTS)}")
    if slot == "define":
        raise Fail("the define slot is chosen by the project's method, not by selection (see `define methods`)")
    plats = project_platforms(p)
    prefs = (p.get("module_prefs") or {}).get(slot, [])
    rows, cands = [], []
    for m in load_modules():
        stale = stale_reason(m)
        for idx, s in enumerate(m["manifest"]["slots"]):
            row = {"module": m["name"], "slot": s["slot"], "index": idx, "selected": False, "platforms": [],
                   "available": None, "reasons": []}
            rows.append(row)
            if s["slot"] != slot:
                row["reasons"].append("slot mismatch")
                continue
            structural = []
            if m.get("disabled"):
                structural.append("module disabled")
            if slot not in SLOT_CONTRACTS:
                structural.append("contract not supported yet")
            common = [x for x in s["platforms"] if x in plats]
            if not common:
                structural.append("no common platform")
            if p.get("kind") not in s["kinds"]:
                structural.append("kind not allowed")
            if s.get("roots") and p.get("root") not in s["roots"]:
                structural.append("root not allowed")
            if s.get("os") and current_os() not in s["os"]:
                structural.append("os not supported")
            blockers = ([stale_blocker(stale)] if stale else []) + [missing_reason(x) for x in missing_requirements(s)]
            row["available"] = not blockers
            row["reasons"].extend(structural + blockers)
            if not structural:
                cands.append({"row": row, "module": m["name"], "index": idx, "common": common,
                              "available": not blockers, "blockers": blockers})
    by_platform = {}
    for plat in plats:
        pool, seen = [], set()
        for c in cands:
            if plat in c["common"] and c["module"] not in seen:
                seen.add(c["module"])
                pool.append(c)
        info = {"status": "none", "module": None, "entry": None, "candidates": [c["module"] for c in pool], "unavailable": []}
        by_platform[plat] = info
        if not pool:
            continue
        avail = [c for c in pool if c["available"]]
        pref = next((c for n in prefs for c in pool if c["module"] == n), None)
        chosen = None
        if pref is not None:
            if pref["available"]:
                chosen = pref
            else:
                info["status"] = "unavailable"
                info["unavailable"] = [{"module": pref["module"], "reasons": pref["blockers"]}]
        elif not avail:
            info["status"] = "unavailable"
            info["unavailable"] = [{"module": c["module"], "reasons": c["blockers"]} for c in pool]
        elif len(avail) == 1:
            chosen = avail[0]
        else:
            info["status"] = "ambiguous"
        if chosen is not None:
            info.update(status="selected", module=chosen["module"], entry=chosen["index"])
        for c in avail:
            if chosen is not None and c is chosen:
                c["row"]["selected"] = True
                c["row"]["platforms"].append(plat)
            elif chosen is not None:
                c["row"]["reasons"].append(f"not preferred for {plat} (module_prefs: {info['module']})")
            elif info["status"] == "ambiguous":
                others = [n for n in info["candidates"] if n != c["module"]]
                c["row"]["reasons"].append(f"ambiguous for {plat}: also {', '.join(others)}")
    return {"project": p["name"], "slot": slot, "project_platforms": plats, "entries": rows, "by_platform": by_platform}


def cmd_module_select(args):
    out(evaluate_selection(find_project(args.project), args.slot))
    return 0


def cmd_module_prefer(args):
    p = find_project(args.project)
    if args.slot not in SLOTS:
        raise Fail(f"unknown slot {args.slot!r}; known: {', '.join(SLOTS)}")
    if args.slot == "define":
        raise Fail("the define slot is chosen with `new --method` / `config set default_method`, not with module prefs")
    m = get_module(args.name)
    if not any(s["slot"] == args.slot for s in m["manifest"]["slots"]):
        raise Fail(f"module {args.name!r} does not fill slot {args.slot!r}")
    prefs = dict(p.get("module_prefs") or {})
    prefs[args.slot] = [args.name] + [n for n in prefs.get(args.slot, []) if n != args.name]
    set_project_fields(p["name"], module_prefs=prefs)
    out({"project": p["name"], "slot": args.slot, "module_prefs": prefs[args.slot]})
    return 0


# ---- modules: run ----

RUN_ID_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z_-]*$")
RUN_STAMP_RE = re.compile(r"^\d{8}-\d{6}")
STATUS_EXIT = {"pass": 0, "ok": 0, "skipped": 0, "fail": 1, "blocked": 3}
KILL_GRACE_S = 5


def refusal(message, code=1, **extra):
    e = Fail(message, code)
    e.extra = extra
    return e


def parse_artifact(raw):
    kind, sep, rest = raw.partition(":")
    if not sep or kind not in ARTIFACT_TYPES or not rest:
        raise Fail(f"--artifact must be TYPE:PATH[:APP_ID] with TYPE in {', '.join(ARTIFACT_TYPES)}")
    app_id = None
    if kind != "url":
        head, sep, tail = rest.rpartition(":")
        if sep and head and "/" not in tail and "\\" not in tail:
            rest, app_id = head, tail or None
        path = Path(rest).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        rest = os.path.normpath(path)
        if not os.path.exists(rest):
            raise Fail(f"artifact {rest} does not exist")
    return {"type": kind, "path": rest, "app_id": app_id}


def compile_artifacts_in(report_file):
    try:
        rep = json.loads(report_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        rep = None
    arts = rep.get("artifacts") if isinstance(rep, dict) else None
    if not isinstance(rep, dict) or rep.get("status") != "ok" or not arts:
        status = rep.get("status") if isinstance(rep, dict) else None
        raise Fail(f"compile report {report_file} has no artifacts (status {status!r})")
    return arts


def find_compile_artifacts(runs_dir, platform, run_id=None):
    """Artifacts of the compile report for `platform`: only in `run_id` when given, else in the newest
    timestamp-named run folder that has one. Returns (run folder name, artifacts)."""
    rel = Path(f"build.compile-{platform}") / "output.json"
    if run_id:
        f = runs_dir / run_id / rel
        if not f.is_file():
            raise Fail(f"no compile report for {platform} in run {run_id}; pass --artifact TYPE:PATH[:APP_ID]")
        return run_id, compile_artifacts_in(f)
    folders = [d for d in runs_dir.iterdir() if d.is_dir() and RUN_STAMP_RE.match(d.name)] if runs_dir.is_dir() else []
    for d in sorted(folders, key=lambda x: x.name, reverse=True):
        if (d / rel).is_file():
            return d.name, compile_artifacts_in(d / rel)
    raise Fail(f"no compile report for {platform} found; pass --artifact TYPE:PATH[:APP_ID]")


def stop_group(proc):
    """SIGTERM the child's process group, wait up to KILL_GRACE_S for it to empty, then SIGKILL."""
    if os.name != "posix":
        proc.terminate()
        try:
            proc.wait(timeout=KILL_GRACE_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGTERM)
    deadline = time.monotonic() + KILL_GRACE_S
    while time.monotonic() < deadline:
        proc.poll()
        try:
            os.killpg(proc.pid, 0)
        except (ProcessLookupError, PermissionError):
            break
        time.sleep(0.05)
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()


def run_process(argv, cwd, timeout, log_path):
    holder = []

    def on_signal(signum, _frame):
        if holder:
            stop_group(holder[0])
        raise SystemExit(128 + signum)

    previous = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(ValueError):  # not the main thread
            previous[sig] = signal.signal(sig, on_signal)
    try:
        with open(log_path, "wb") as log:
            try:
                proc = subprocess.Popen(argv, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                                        start_new_session=(os.name == "posix"))
            except OSError as e:
                return None, f"cannot start module: {e}"
            holder.append(proc)
            try:
                return proc.wait(timeout=timeout), None
            except subprocess.TimeoutExpired:
                stop_group(proc)
                return None, "timeout"
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def cmd_module_run(args):
    try:
        return module_run(args)
    except Fail as e:
        out({"status": "refused", "reason": str(e), "project": args.project, "slot": args.slot, "platform": args.platform,
             **getattr(e, "extra", {})})
        raise


def module_run(args):
    p = find_project(args.project)
    if args.platform not in PLATFORMS:
        raise Fail(f"unknown platform {args.platform!r}; known: {', '.join(PLATFORMS)}")
    if args.slot not in SLOT_CONTRACTS:
        raise Fail(f"slot {args.slot!r} has no contract yet; runnable: {', '.join(SLOT_CONTRACTS)}")
    sel = evaluate_selection(p, args.slot)["by_platform"].get(args.platform, {"status": "none", "candidates": [], "unavailable": []})
    cands = sel["candidates"]
    if sel["status"] == "none":
        raise refusal(f"no module selected for {args.slot} on {args.platform}", candidates=cands)
    if sel["status"] == "ambiguous":
        raise refusal(f"ambiguous for {args.slot} on {args.platform}: {', '.join(cands)}; run `module prefer`", candidates=cands)
    if sel["status"] == "unavailable":
        detail = "; ".join(f"{u['module']}: {', '.join(u['reasons'])}" for u in sel["unavailable"])
        raise refusal(f"module unavailable for {args.slot} on {args.platform}: {detail}", 3,
                      candidates=cands, unavailable=sel["unavailable"])
    mod = get_module(sel["module"])
    stale = stale_reason(mod)
    if stale:
        raise refusal(f"module {mod['name']} is {stale_blocker(stale)}", 3, candidates=cands)
    entry = mod["manifest"]["slots"][sel["entry"]]
    in_name, out_name = SLOT_CONTRACTS[args.slot]

    project = str(Path(p["path"]))
    runs_dir = docs_base_of(p) / "han" / "runs"
    artifacts = [parse_artifact(a) for a in args.artifact or []]
    run_id = args.run
    if run_id and not RUN_ID_RE.match(run_id):
        raise Fail(f"invalid run id {run_id!r}")
    if args.slot == "build.verify" and not artifacts:
        found_id, artifacts = find_compile_artifacts(runs_dir, args.platform, run_id)
        run_id = found_id
    run_id = run_id or datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = runs_dir / run_id / f"{args.slot}-{args.platform}"
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    input_path, output_path = out_dir / "input.json", out_dir / "output.json"
    if args.slot == "build.compile":
        data = {"contract": in_name, "project": project, "platform": args.platform, "out_dir": str(out_dir), "variant": None}
    else:
        data = {"contract": in_name, "project": project, "platform": args.platform, "out_dir": str(out_dir),
                "artifacts": artifacts,
                "launch": {"activity": args.launch_activity, "deeplink": args.launch_deeplink}, "settle_s": 5}
    write_json(input_path, data)

    argv = substitute(entry["entry"]["argv"], {"${MODULE_ROOT}": mod["root"], "{input}": str(input_path),
                                               "{output}": str(output_path)})
    code, problem = run_process(argv, project, entry["timeout_s"], out_dir / "runner.log")
    report, reason = None, None
    if problem == "timeout":
        status, summary, reason = "blocked", f"module timed out after {entry['timeout_s']} s", "timeout"
    elif problem:
        status, summary, reason = "blocked", problem, problem
    else:
        errors = []
        try:
            report = json.loads(output_path.read_text(encoding="utf-8"))
            errors = validate_contract(out_name, report, out_dir=str(out_dir))
            if isinstance(report, dict) and report.get("platform") != args.platform:
                errors.append(f"platform must be {args.platform!r}")
        except OSError:
            errors = ["output.json was not written"]
        except json.JSONDecodeError as e:
            errors = [f"output.json is not valid JSON: {e}"]
        if errors:
            status, summary, reason = "fail", "invalid report: " + "; ".join(errors[:3]), "invalid report"
        else:
            status, summary = report["status"], report["summary"]
    result = {"module": mod["name"], "slot": args.slot, "platform": args.platform, "status": status, "summary": summary,
              "report": str(output_path) if output_path.is_file() and reason not in ("timeout",) else None,
              "exit_code": code, "run": run_id, "run_dir": str(out_dir)}
    if reason:
        result["reason"] = reason
    runs_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().isoformat(timespec="seconds")
    with open(runs_dir / "index.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"time": stamp, **result}, ensure_ascii=False) + "\n")
    out(result)
    return STATUS_EXIT.get(status, 1)


MODULE_ACTIONS = {"add": cmd_module_add, "discover": cmd_module_discover, "list": cmd_module_list, "remove": cmd_module_remove, "check": cmd_module_check,
                  "select": cmd_module_select, "prefer": cmd_module_prefer, "run": cmd_module_run,
                  "disable": cmd_module_set_enabled, "enable": cmd_module_set_enabled}


def cmd_module(args):
    return MODULE_ACTIONS[args.action](args)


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
        nxt = effective_next(project)
        nxt = nxt.get("text") if isinstance(nxt, dict) else None
        stage = f", stage {project['stage']}" if project.get("stage") and project.get("phase") == "define" else ""
        status = f"; status: {project['status_line']}" if project.get("status_line") else ""
        where = f"; documents in {project['docs_base']}/han" if project.get("docs") == "outside" and project.get("docs_base") else ""
        lines.append(clip(f"Han project: {project.get('name')} ({project.get('kind')}, {project.get('method')} method, "
                          f"{project.get('lane')} lane, phase {project.get('phase')}{stage}){status}{where}; next: {nxt or 'none'}"))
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


INTENT_GUIDE = """\
Han: how to work in this session. Read the intent from the user's message; show no menu and do not ask for a mode. It can change with any message.
- Talk (the default: ideas, brainstorming, questions): think along, challenge, compare options, recommend. Create no project, document or file.
- Research or learn: answer a quick question directly; for a real investigation use the matching route (such as `research` or `learn`).
- Task in existing code: use the `task` route when there is one, otherwise just do the work. It does not need a Han project.
- Project: run /han:idea only when the user clearly asks to start or build a project; an idea alone is talk. In a Han project, follow its next step when the user asks to continue it.
Routes are the user's own choice of command per job, on the `Han place` line or listed as defaults here. Use one only when the request clearly is that job, and say which in one line.
When a talk reaches something worth keeping, offer once, in one line, to save it as a note (/han:bilgi add) or to turn it into a project (/han:idea). Do neither unasked."""


def intent_context(cwd):
    """How to work in this session, plus the default routes for jobs the place has no route of its own for.
    Empty without a config or when `intent_guide` is false."""
    try:
        cfg = load_config()
    except Missing:
        return ""
    if cfg["intent_guide"] is False:
        return ""
    routes = cfg["routes"] if isinstance(cfg["routes"], dict) else {}
    own = {}
    try:
        own = (han_memory.match_place(cwd, cfg=cfg)["place"] or {}).get("routes") or {}
    except Exception as e:
        print(f"han context: places: {e}", file=sys.stderr)
    shown = "; ".join(f"{clip(str(j), 40)} → {clip(str(t), 120)}" for j, t in sorted(routes.items()) if j not in own)
    return INTENT_GUIDE + (f"\nDefault routes: {clip(shown, 600)}" if shown else "")


def full_context(cwd):
    """The session context: the project and plugin lines (at most CONTEXT_LIMIT), the intent guide and the memory
    index, 8,000 in all."""
    text = build_context(cwd)
    try:
        guide = intent_context(cwd)
    except Exception as e:
        print(f"han context: intent guide: {e}", file=sys.stderr)
        guide = ""
    text = "\n".join(x for x in (text, guide) if x)
    try:
        extra = han_memory.memory_context(cwd, han_memory.CONTEXT_BUDGET - len(text) - 1)
    except BaseException as e:
        print(f"han context: memory: {e}", file=sys.stderr)
        extra = ""
    return "\n".join(x for x in (text, extra) if x)


def cmd_context(args):
    try:
        text = full_context(args.cwd or os.getcwd())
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
    n.add_argument("--method")
    n.add_argument("--lane")
    n.add_argument("--language")
    n.set_defaults(fn=cmd_new)

    ad = sub.add_parser("adopt")
    ad.add_argument("--path", required=True)
    ad.add_argument("--name", required=True)
    grp = ad.add_mutually_exclusive_group()
    grp.add_argument("--root")
    grp.add_argument("--kind", choices=list(KINDS))
    ad.add_argument("--method")
    ad.add_argument("--lane")
    ad.add_argument("--language")
    ad.add_argument("--git-init", action="store_true")
    ad.add_argument("--docs", choices=["outside", "inside"], default="outside")
    ad.set_defaults(fn=cmd_adopt)

    dt = sub.add_parser("detach")
    dt.add_argument("--name", required=True)
    dt.set_defaults(fn=cmd_detach)

    cy = sub.add_parser("cycle")
    cy.add_argument("--name", required=True)
    cy.add_argument("--title", required=True)
    cy.set_defaults(fn=cmd_cycle)

    sub.add_parser("list").set_defaults(fn=cmd_list)

    w = sub.add_parser("where")
    w.add_argument("--cwd")
    w.set_defaults(fn=cmd_where)

    ph = sub.add_parser("phase")
    ph.add_argument("--name", "--project", dest="name", required=True)
    ph.add_argument("--to", required=True)
    ph.add_argument("--approved", action="store_true")
    ph.set_defaults(fn=cmd_phase)

    ck = sub.add_parser("check")
    ck.add_argument("--name", "--project", dest="name", required=True)
    ck.add_argument("--to")
    ck.add_argument("--stage", help="deprecated alias of --to")
    ck.set_defaults(fn=cmd_check)

    df = sub.add_parser("define")
    df.add_argument("action", choices=["report", "gate", "update", "guide", "methods"])
    df.add_argument("--name")
    df.add_argument("--to")
    df.add_argument("--approved", action="store_true")
    df.add_argument("--file")
    df.add_argument("--which")
    df.set_defaults(fn=cmd_define)

    pl = sub.add_parser("plugin")
    pl.add_argument("action", choices=["add", "remove", "list"])
    pl.add_argument("--file")
    pl.add_argument("--name")
    pl.set_defaults(fn=cmd_plugin)

    cx = sub.add_parser("context")
    cx.add_argument("--cwd")
    cx.set_defaults(fn=cmd_context)

    pf = sub.add_parser("platforms")
    pf.add_argument("--project", required=True)
    pf.add_argument("--set")
    pf.set_defaults(fn=cmd_platforms)

    md = sub.add_parser("module")
    md.add_argument("action", choices=list(MODULE_ACTIONS))
    md.add_argument("--path")
    md.add_argument("--plugin")
    md.add_argument("--name")
    md.add_argument("--project")
    md.add_argument("--slot")
    md.add_argument("--platform")
    md.add_argument("--report")
    md.add_argument("--run")
    md.add_argument("--artifact", action="append")
    md.add_argument("--launch-activity")
    md.add_argument("--launch-deeplink")
    md.set_defaults(fn=cmd_module)

    ct = sub.add_parser("contract")
    ct.add_argument("action", choices=["validate"])
    ct.add_argument("--contract", required=True)
    ct.add_argument("--file", required=True)
    ct.set_defaults(fn=cmd_contract)

    po = sub.add_parser("policy")
    po.add_argument("--project", required=True)
    po.set_defaults(fn=cmd_policy)
    han_memory.add_parsers(sub)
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
    if args.cmd == "module":
        need = {"add": [], "discover": [], "remove": ["name"], "check": ["name"], "select": ["project", "slot"],
                "prefer": ["project", "slot", "name"], "run": ["project", "slot", "platform"], "list": [],
                "disable": ["name"], "enable": ["name"]}[args.action]
        missing = [f"--{k}" for k in need if not getattr(args, k)]
        if missing:
            raise Fail(f"{', '.join(missing)} required for module {args.action}", 2)
        if args.action == "add" and bool(args.path) == bool(args.plugin):
            raise Fail("module add needs exactly one of --path or --plugin", 2)
        if args.plugin and args.action != "add":
            raise Fail("--plugin is only for module add", 2)
        if args.report and not args.slot:
            raise Fail("--report needs --slot", 2)
        if args.launch_activity and args.launch_deeplink:
            raise Fail("--launch-activity and --launch-deeplink are mutually exclusive", 2)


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
