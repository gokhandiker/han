# Han design

Han (a Turkish caravanserai-workshop where many crafts work under one roof) is a Claude Code plugin that gives one steady workspace for building AI tools and plugins. Han (0.3 and later) is a **method-agnostic core** plus **method modules**: the core keeps the registry, the phases, the policies and the build flow; how a project is *defined* (interview, documents, approvals) belongs to a method module in the `define` slot. Han ships two: `spec` (brief, spec, plan, tasks; the default) and `quick` (one scope file). Everything except the name is in English. Documents Han writes for a project and chat summaries use the language in settings (`en` default, `tr` optional).

This file is the contract all parts follow. If code and this file disagree, fix one of them in the same change. The define contract (what a method module must provide) is [define.md](define.md); the build-slot module contract is [modules.md](modules.md); places, memory, the session index, the rules file and harvest are in [memory.md](memory.md); the documents of the built-in methods are described by their own guides under `modules/<name>/guides/`.

## Principles

- **Core knows no method.** `tools/han.py` has no document names, no requirement or task formats, no approval rules: it asks the project's method module (`report`, `gate`, `update`) and mirrors the answer. A test greps the core for method vocabulary.
- **Talk first.** A session is a conversation until the user asks for something else; Han never turns an idea into a project unasked. The intent guide says so at every session start and names no third-party command: those come from the user's routes.
- **Light flow, human gates.** The method decides where the human approvals are; the core only refuses to move on without a passing gate.
- **Living documents.** Every build round keeps the method's documents true to the code, through the method (`define update`). Tests and the independent review are the real guard; documents must not drift.
- **Deterministic checks around the model.** Project creation, registry, gates, reports and hook context are done by Python (≥ 3.10, stdlib only); the model interviews, writes and judges.
- **Generic plugin slots.** Han ships with no knowledge of any other plugin. The user registers plugins in `plugins.json`; Han proposes them at the right stage and asks before running one.
- **Personal and work are separated by policy.** Every project belongs to a root with a kind (`personal` or `work`). Work projects never get public remotes and never get AI attribution in commits.
- **Memory follows the user, not the project.** Notes live in the data home (a local git repository), never in a project or place folder; the session index shows the common notes and the notes of the place's own domain only. See [memory.md](memory.md).
- **The repository holds no personal data.** Paths, roots and registered plugins live only in the data home.

## Layout

```
han/                                   (this repository)
  .claude-plugin/plugin.json, marketplace.json
  skills/idea/SKILL.md                 /han:idea    choose method + lane, create the project, follow the method's idea guide
  skills/spec/SKILL.md                 /han:spec    follow the method's define guide
  skills/build/SKILL.md                /han:build   method-agnostic build
  skills/status/SKILL.md               /han:status
  skills/config/SKILL.md               /han:config
  skills/plugins/SKILL.md              /han:plugins
  skills/modules/SKILL.md              /han:modules
  skills/yer/SKILL.md                  /han:yer     places (0.6)
  skills/bilgi/SKILL.md                /han:bilgi   memory: ask, add, review (0.6)
  skills/hasat/SKILL.md                /han:hasat   harvest auto-memory (0.6)
  agents/builder.md                    han:builder
  agents/reviewer.md                   han:reviewer
  hooks/hooks.json                     SessionStart → han.py context (project line, plugins, intent guide, memory index)
  tools/han.py, tools/han_memory.py, tools/test_han.py, tools/test_memory.py, tools/fixtures/
  modules/spec/                        built-in method: han-module.json, tools/method.py, guides/, templates/, tests/
  modules/quick/                       built-in method: same shape
  templates/en/, templates/tr/         core project files only: CLAUDE.md, README.md, claude-block.md (adopt)
  defaults/config.json, defaults/plugins.json
  docs/design.md, docs/define.md, docs/modules.md, README.md, LICENSE (MIT), .gitignore

~/.han/                                (data home; override with HAN_HOME)
  config.json  plugins.json  modules.json  projects.json
  places.json  memory/                 0.6: places and memory, a local git repo; see memory.md

<root>/<project>/                      (a project Han manages)
  CLAUDE.md  README.md  .gitignore     written by the core; CLAUDE.md lists the method's documents
  han/…                                the method's documents (names come from the method; `define report` lists them)
  han/archive/<date>-<slug>/           earlier work cycles (the method's documents of each finished cycle)
  han/runs/                            define and module runs (git-ignored)
```

An adopted project is an existing folder with the same `han/` folder added; there Han also owns one marked block in `CLAUDE.md` and one in `.gitignore` (see Adoption and cycles).

Skills, agents and hooks call the tool as `python3 "${CLAUDE_PLUGIN_ROOT}/tools/han.py" <command>`.

## Settings: `config.json`

```json
{
  "language": "en",
  "parallel_devices": false,
  "default_method": "spec",
  "disabled_modules": [],
  "intent_guide": true,
  "routes": {},
  "workspaces_dir": null,
  "roots": [
    {"id": "personal", "path": "~/projects/personal", "kind": "personal", "description": "Personal projects"},
    {"id": "work", "path": "~/projects/work", "kind": "work", "description": "Work projects"}
  ],
  "policies": {
    "personal": {"public_remote_allowed": true,  "ai_attribution": false, "git_email": null},
    "work":     {"public_remote_allowed": false, "ai_attribution": false, "git_email": null}
  }
}
```

- `language`: `en` | `tr`. `parallel_devices`: `true` lets `/han:build` run module steps for several platforms in parallel.
- `default_method`: the method `new` uses without `--method`; must be a registered, enabled method (`config set default_method NAME` checks).
- `disabled_modules`: built-in modules switched off with `module disable`; a disabled method cannot be chosen for new projects, and a project using it is refused with a hint until it is enabled.
- `workspaces_dir`: where adopted projects keep their documents when adopted with outside documents (default `<data home>/workspaces`; `config set workspaces_dir ABSOLUTE_PATH`). Each project gets `<workspaces_dir>/<name>/`.
- `intent_guide`: `false` leaves the intent guide out of the session context. `routes`: default routes, job → one line of at most 200 characters (`config set routes.<job> TEXT`, `null` removes), shown in every folder for jobs the matched place has no route of its own for.
- `roots`: where projects are created. `id` matches `^[a-z0-9][a-z0-9-]*$`; `path` may start with `~`; `kind` is `personal` | `work`. The defaults are placeholders; `/han:config` asks for real roots on first use.
- `policies.<kind>.git_email`: when set, `new` writes it as the repo-local `user.email`. `ai_attribution`: when false, commits made by the build flow carry no AI co-author or "generated with" lines.

## Projects: `projects.json`

```json
[{"name": "my-tool", "path": "/abs/path/my-tool", "root": "personal", "kind": "personal",
  "method": "spec", "lane": "standard", "phase": "define", "stage": "brief-approved",
  "status_line": "brief approved", "next": {"text": "Run /han:spec …", "command": "/han:spec"},
  "language": "en", "created": "YYYY-MM-DD", "updated": "YYYY-MM-DD",
  "platforms": [], "platforms_manual": false, "module_prefs": {},
  "adopted": false, "docs": "inside", "docs_base": "/abs/path/my-tool",
  "cycle": 1, "cycles": [], "cycle_started": "YYYY-MM-DD"}]
```

- `name` matches `^[a-z0-9][a-z0-9-]*$` and is unique. `language` is fixed at `new`.
- `method`: the define module chosen at `new`, never changed afterwards (it would orphan the documents). `lane`: opaque, from the method (the spec method offers `standard` and `fast`). `stage`: the method's own current step, opaque to the core. `status_line` and `next` are a cache of the last method report so `list`, `where`, `status` and the session hook never run a module.
- `phase` is the core's: `define` → `building` → `done`, plus `parked` and `dropped`. Details in [define.md](define.md) (Lifecycle).
- `platforms`, `module_prefs`: see [modules.md](modules.md).
- `docs`: `inside` (the documents are in the project folder; `new` always does this, and a missing value is read as `inside`) or `outside` (a separate workspace). `docs_base`: the folder that holds `han/` (the project path, or the workspace). Define requests carry it as `docs_base`; see [define.md](define.md). `path` is always the code folder, and `where` matches it.
- `adopted`: true when the project was registered with `adopt` (also `claude_md_created` and `gitignore_created`, so `detach` knows whether it may delete those files). `cycle`: the number of the running work cycle (default 1); `cycles`: finished cycles `{cycle, title, archived_to, started, finished}`.
- Entries written by Han 0.2 (no `method`) are read as method `spec`: the old phase becomes the stage, `full` becomes `standard`.

## Plugins: `plugins.json`

Ships as `[]`. Each entry:

```json
{
  "name": "example",
  "command": "/example:run",
  "summary": "What it does, one sentence.",
  "stages": ["define", "build", "release"],
  "use_when": "Concrete trigger.",
  "avoid_when": "When not to use it.",
  "kinds": ["personal", "work"],
  "cost": "low | medium | high",
  "added": "YYYY-MM-DD"
}
```

- `summary`, `use_when` and `avoid_when` are at most 160 characters each.
- `name` matches `^[a-z0-9][a-z0-9-]*$`; `command` matches `^/[a-z0-9-]+(:[a-z0-9-]+)?$`; `stages` ⊆ {define, build, release} ∪ the `plugin_stages` declared by registered and built-in methods (the `spec` method declares `idea` and `spec`); `kinds` ⊆ {personal, work}. `define` covers any step of a project's define phase; `idea` and `spec` are older, narrower names.
- Han only proposes a plugin whose stage matches the project's phase and stage and whose `kinds` include the project kind, and always asks before running it.

## Modules and methods

Two kinds of module fill slots and talk to the core only through JSON files:
- **Method modules** (slot `define`): own the define phase of a project. Built-ins are registered automatically from `modules/*/han-module.json` and can be disabled but not removed. Contract: [define.md](define.md).
- **Build modules** (`build.compile`, `build.verify`): platform-specific steps, registered by the user. Contract: [modules.md](modules.md).

Han names no third-party module; the user registers them (`modules.json`, `/han:modules`), by path or by the id of a plugin installed through a Claude Code marketplace (`--plugin name@marketplace`; such entries follow plugin updates, and `module discover` lists installed and marketplace-offered module plugins; see [modules.md](modules.md)). The Claude config dir is `CLAUDE_CONFIG_DIR`, else `~/.claude`; Han only reads it.

## Lifecycle and gates

The core's phases and what moves a project between them are defined in [define.md](define.md): `define` stages belong to the method (the core asks the module's `gate`), `building` requires the method's report to say `ready` and a passing gate, `done` requires every task done and a passing gate. `check --name N [--to T]` is a dry run of the gate (and prints the report's errors, warnings and open counts), `phase --name N --to define:<stage>|building|done|parked|dropped|resume [--approved]` performs the move. `--approved` is the user's explicit approval, passed only after the model has asked: the module refuses an approval stage without it.

## CLI: `tools/han.py`

JSON on stdout for every command except `context`; errors to stderr. Exit 1 on validation failure or refusal, 2 on usage/environment errors, 3 when a module is blocked or unavailable; I/O errors (`OSError`, including a missing `git` executable) print a clear message and exit 2.

| Command | Behaviour |
|---|---|
| `init` | Create data home; copy `defaults/config.json` and `defaults/plugins.json` if missing; create `projects.json` and `modules.json` as `[]`. Idempotent. |
| `config get [key]` / `config set <key> <value>` | `language`, `parallel_devices`, `default_method`, `intent_guide`, `routes.<job>`, and `policies.<kind>.<field>` (dotted). |
| `root add --id ID --path PATH --kind personal\|work [--description TEXT]` / `root remove --id ID` / `root list` | Manage roots; `add` expands `~`, normalises the path, rejects a path that exists but is not a directory, requires the parent to exist. |
| `new --name N --root R [--method M] [--lane L] [--language en\|tr]` | Refuse if the name exists or the folder is non-empty. Create the folder, `git init -b main`, set `user.email` per policy, run the method's `scaffold`, write the core `CLAUDE.md`, `README.md` and `.gitignore`, detect platforms, register the project. Prints the entry plus `docs_dir`, `docs` (from the method's report) and absolute `guides`. |
| `adopt --path DIR --name N [--root R \| --kind K] [--method M] [--lane L] [--language X] [--git-init] [--docs outside\|inside]` | Adopt an existing folder in place (see Adoption and cycles). Prints the entry plus `docs_dir`, `docs` (the report's documents), `docs_mode`, `guides`, `warnings` and what was touched. |
| `detach --name N` | Unregister a project; for an adopted one remove Han's blocks from `CLAUDE.md` and `.gitignore`; `han/` stays. |
| `cycle --name N --title SLUG` | Archive the documents of a `done` or `dropped` project and scaffold a new cycle. |
| `list` / `where [--cwd PATH]` | All projects with `phase`, `stage`, `method`, `lane`, `kind`, `path` and `next`; the project containing cwd, or `null`. |
| `phase --name N --to TARGET [--approved]` | See Lifecycle. Replaces the 0.2 `phase --set`. |
| `check --name N [--to T]` | Dry run of the gate for T (`define:<stage>` names are given without the prefix, plus `build` and `done`); without `--to`, the current report's gate. `--stage` is a deprecated alias of `--to`. |
| `define methods` | The registered methods with summary, lanes, default lane, `default`, `disabled`, guide paths. |
| `define report --name N` | The method's `define-report/v1` (stage, ready, requirements with acceptance ids, tasks, docs, next). |
| `define guide --name N [--which idea\|define]` | `{path, content}` of the method's guide; exit 1 when the method has none of that kind. |
| `define gate --name N --to T [--approved]` | The module's gate verdict. |
| `define update --name N --file actions.json` | Apply `task_done`, `task_reopen`, `decision` and `note` actions through the module. |
| `plugin add --file PATH` / `plugin remove --name NAME` / `plugin list` | Advisory plugins. |
| `platforms --project N [--set p1,p2]` | Detect (or set) the project's platforms. |
| `module add\|discover\|list\|remove\|check\|select\|prefer\|run\|disable\|enable …` | Module registry, selection and runs; see [modules.md](modules.md) and [define.md](define.md). |
| `contract validate --contract NAME/v1 --file FILE` | Validate a contract file (build slots and define contracts). |
| `context [--cwd PATH]` | For the SessionStart hook: plain text. Up to 2,000 characters for the project line (name, kind, method, lane, phase, stage, status line, next text) and the registered plugins filtered to its kind, then the intent guide with the default routes (unless `intent_guide` is false), then the memory index (place line, common, domain and project notes), 8,000 characters in all. Never runs a module, never fails the session. |
| `place add\|set\|list\|match\|remove …` | Places: the folders Claude is opened in (domain, remotes, routes); see [memory.md](memory.md). |
| `memory add\|show\|move\|trust\|lint\|index\|search\|where\|context\|rules build …` | The memory store, search, the session index and the generated rules file; see [memory.md](memory.md). |
| `harvest scan\|apply\|restore\|source …` | Read auto-memory, propose promotions, apply approved ones with backups; see [memory.md](memory.md). |
| `policy --project N` | The effective policy for the project's kind. |

## Adoption and cycles

**Adopt.** `adopt` registers a folder that already exists, where it is. Refused: a path that is not a directory, `/`, `$HOME`, a configured root itself, a path inside or containing a registered project, a folder that already has `han/`, a folder that is not a git work tree (exit 2 with the hint to run `git init` or pass `--git-init`, which initialises git and changes nothing else), a kind that cannot be determined (the kind comes from the root containing the path, else `--kind`), and a method not allowed for the kind or root. **Where the documents go.** Outside (the default): `<workspaces_dir>/<name>/han/…`, with `han/runs/` and `han/archive/` beside the documents, in a workspace that is its own git repo (`git init -b main`, `.gitignore` with `han/runs/`); the workspace must not exist non-empty. Han writes nothing into the project (no `han/`, no `CLAUDE.md` or `.gitignore` change; only `--git-init`, when given, touches the project's git); `where` and the session hook still match the code folder and report the documents folder. Inside (`--docs inside`): what follows. The workspace is committed by Han itself after adopt and after each `cycle` (policy `git_email` if set, no attribution); `/han:build` commits document changes there. A failed outside adopt removes the workspace it created. After a `detach` the workspace stays, so adopting the same name again needs that folder moved or removed first.

What Han touches in the repository with `--docs inside`, and nothing else:
- `han/` (new): the method's documents, scaffolded with `existing: true`.
- `CLAUDE.md`: a block between `<!-- han:start -->` and `<!-- han:end -->`, rendered from `templates/<lang>/claude-block.md` (the method, the lane, the documents and where decisions go). Appended after a blank line, replaced in place when a block exists, the file created with only the block when missing.
- `.gitignore`: a block between `# han:start` and `# han:end` ignoring `han/runs/`, same rules.
- Never `README.md`, never `user.email`: when the policy's `git_email` differs from the repository's effective one, the result carries a warning.
Any failure removes `han/` (and a `.git` that `--git-init` created) and restores `CLAUDE.md` and `.gitignore` byte for byte, or deletes them if they did not exist. `/han:build` in an adopted project moves off the repo's default branch before the first commit of a cycle (`han/<project>-c<cycle>`); Han never pushes on its own.

**Detach.** `detach` unregisters; for an outside project the workspace stays and its path is printed; for an inside adopted project it removes the two blocks (deleting `CLAUDE.md` or `.gitignore` only when Han created it and the block was all it contained). `han/` is left in place.

**Cycles.** `done` ends a cycle, not the project. `cycle` (phase `done` or `dropped`) moves the method's documents to `han/archive/<date>-<slug>/`, keeps the decisions document (project-level and continuous for every method: when a method's decisions log is its how-document, the core keeps `han/decisions.md`, seeds it at the first `cycle` from the archived document's dated list entries and routes `decision` updates there), re-runs the method's scaffold with `existing: true` and `archives`, and puts the project back in `define` with the next cycle number. The idea guides of both methods read the README, layout, build and test setup and every archive folder before interviewing, and interview about this cycle's change only. Moves are rolled back when the scaffold fails.

## Flow

**idea** (`/han:idea [idea text]`): `init` → roots (config flow if placeholders) → choose the method (`define methods`; default from config; `quick` offered for small work) and lane → root and name → `new` → `define guide --which idea` and follow it: the method's guide interviews, writes the first documents, dry-runs the gate and, after the user's explicit yes, runs `phase … --approved`.

**idea, existing folder or finished project**: in a git work tree that is not a Han project `/han:idea` offers to adopt it (`adopt`); in a `done` or `dropped` project it offers a new cycle (`cycle`). Both continue with the method's idea guide.

**spec** (`/han:spec [project]`): `define report` → `define guide --which define` and follow it. A method without a define guide says so and the skill points to `/han:build` when the report is `ready`.

**build** (`/han:build [project] [task ids]`): `define report`; the project must be in phase `building` (or `define` and `ready`, then `check --to build` and `phase --to building`) → waves from the open tasks (`parallel`, `owns` overlaps split waves) → one `han:builder` per task (task, referenced requirements with acceptance ids, the how-document to read in full) → project tests → build modules once per round (see modules.md) → `han:reviewer` against all requirements' acceptance ids (with the method's read-only context documents) → one fix round → `define update` marks tasks done and records decisions, then the method's build guide (if any) updates the documents to match the code → commit under the policy → `check --to done`, user confirms, `phase --to done`.

**status**, **plugins**, **modules**, **config**: thin wrappers over `list`, `plugin`, `module` and `config`.

## Agents

- `han:builder` — model `sonnet`, effort `medium`. Tools: Read, Edit, Write, Bash, Grep, Glob. Implements only its task inside the project path, writes or updates tests for its acceptance items, runs them, does not commit and does not edit the project's documents.
- `han:reviewer` — model `sonnet`, effort `medium`. Tools: Read, Grep, Glob. Read-only review of the change against the requirements' acceptance ids and the how-document: unmet items, bugs, missing tests, scope creep. Findings ranked, each with file:line and the acceptance id.

## Privacy

- No personal data, paths or plugin names in this repository; defaults are placeholders.
- Work projects: no public remote, no AI attribution, nothing from a work project is copied into a personal project or a public repository.
