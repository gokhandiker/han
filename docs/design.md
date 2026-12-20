# Han design

Han (a Turkish caravanserai-workshop where many crafts work under one roof) is a Claude Code plugin that gives one steady workspace for building AI tools and plugins: an idea becomes a brief, the brief becomes a spec, the spec becomes tasks, and tasks are built and reviewed. Everything except the name is in English. Documents Han writes for a project (brief, spec, plan, tasks, decisions) and chat summaries use the language in settings (`en` default, `tr` optional).

This file is the contract all parts follow. If code and this file disagree, fix one of them in the same change.

## Principles

- **Light spec-driven flow.** Two human gates only: brief approved, spec approved. Small work takes a fast lane (brief → tasks, no spec).
- **Living documents.** Every build round updates spec, plan and tasks to match the code. Tests and the independent review are the real guard; documents must not drift.
- **Deterministic checks around the model.** Project creation, registry, document checks and hook context are done by `tools/han.py` (Python ≥ 3.10, stdlib only).
- **Generic plugin slots.** Han ships with no knowledge of any other plugin. The user registers plugins in `plugins.json`; Han proposes them at the right stage and asks before running one.
- **Personal and work are separated by policy.** Every project belongs to a root with a kind (`personal` or `work`). Work projects never get public remotes and never get AI attribution in commits.
- **The repository holds no personal data.** Paths, roots and registered plugins live only in the data home.

## Layout

```
han/                                   (this repository)
  .claude-plugin/plugin.json, marketplace.json
  skills/idea/SKILL.md                 /han:idea
  skills/spec/SKILL.md                 /han:spec
  skills/build/SKILL.md                /han:build
  skills/status/SKILL.md               /han:status
  skills/config/SKILL.md               /han:config
  skills/plugins/SKILL.md              /han:plugins
  skills/modules/SKILL.md              /han:modules
  agents/builder.md                    han:builder
  agents/reviewer.md                   han:reviewer
  hooks/hooks.json                     SessionStart → han.py context
  tools/han.py, tools/test_han.py, tools/fixtures/
  templates/en/*.md, templates/tr/*.md
  defaults/config.json, defaults/plugins.json
  docs/design.md, docs/modules.md, README.md, LICENSE (MIT), .gitignore

~/.han/                                (data home; override with HAN_HOME)
  config.json  plugins.json  modules.json  projects.json

<root>/<project>/                      (a project Han manages)
  CLAUDE.md                            project rules for Claude; points to han/
  README.md
  .gitignore                           (written by `new` only if absent)
  han/brief.md  han/spec.md  han/plan.md  han/tasks.md  han/decisions.md
  han/runs/                            module runs (git-ignored)
```

Skills, agents and hooks call the tool as `python3 "${CLAUDE_PLUGIN_ROOT}/tools/han.py" <command>`.

## Settings: `config.json`

```json
{
  "language": "en",
  "parallel_devices": false,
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

- `language`: `en` | `tr`.
- `parallel_devices`: `false` by default; `true` lets `/han:build` run module steps for several platforms in parallel (settable with `config set parallel_devices true|false`).
- `roots`: where projects are created. `id` matches `^[a-z0-9][a-z0-9-]*$`; `path` may start with `~`; `kind` is `personal` | `work`. The defaults are placeholders; `/han:config` asks the user for real roots on first use.
- `policies.<kind>.git_email`: when set, `new` writes it as the repo-local `user.email`; `null` leaves git config alone.
- `ai_attribution`: when false, commits made by Han's build flow carry no AI co-author or "generated with" lines.

## Projects: `projects.json`

```json
[{"name": "my-tool", "path": "/abs/path/my-tool", "root": "personal", "kind": "personal",
  "lane": "full", "phase": "idea", "language": "en", "created": "YYYY-MM-DD", "updated": "YYYY-MM-DD",
  "platforms": [], "platforms_manual": false, "module_prefs": {}}]
```

- `name` matches `^[a-z0-9][a-z0-9-]*$` and is unique.
- `language`: `en` | `tr`, fixed when the project is created (`new --language`, default from config). All project documents are written in, and checked against, this language, never the current global config; changing the global language does not affect existing projects. Projects without the field fall back to the global config language.
- `platforms`: subset of `android, ios, web, desktop, cli, library`, detected by `platforms` (once by `new`); `platforms_manual: true` after `platforms --set`, which detection never overwrites. `module_prefs`: `{slot: [module names, preferred first]}`. Entries without these fields count as empty.
- `lane`: `full` (brief → spec → plan/tasks → build) or `fast` (brief → tasks → build).
- `phase`: `idea` → `brief-approved` → `spec-approved` → `building` → `done`; also `parked`, `dropped`. Fast lane skips `spec-approved`.
- Phase rules: forward moves may not skip a phase; backward moves are allowed. From `parked`/`dropped` you resume at `idea` or `brief-approved` only (never directly further). `done` requires `open_tasks == 0` in tasks.md (the `build` check's open-task count); the error names the open count.
- `next` step by phase: idea → `/han:idea` (finish brief); brief-approved → `/han:spec` (full) or `/han:build` (fast); spec-approved/building → `/han:build`; done/parked/dropped → none.

## Plugins: `plugins.json`

Ships as `[]`. Each entry:

```json
{
  "name": "example",
  "command": "/example:run",
  "summary": "What it does, one sentence.",
  "stages": ["idea", "spec", "build", "release"],
  "use_when": "Concrete trigger.",
  "avoid_when": "When not to use it.",
  "kinds": ["personal", "work"],
  "cost": "low | medium | high",
  "added": "YYYY-MM-DD"
}
```

- `summary`, `use_when` and `avoid_when` are at most 160 characters each; `add` rejects longer values.
- `name` matches `^[a-z0-9][a-z0-9-]*$`; `command` matches `^/[a-z0-9-]+(:[a-z0-9-]+)?$`; `stages` ⊆ {idea, spec, build, release}; `kinds` ⊆ {personal, work}.
- Han only proposes a plugin whose stage matches the current phase and whose `kinds` include the project kind, and always asks before running it.

## Modules

Platform- and tool-specific steps (compile, verify on a device) live in separate module plugins that fill slots and talk to Han through files. Han names no module; the user registers them (`modules.json`, `/han:modules`). The full contract (manifest, slots, selection, run folders, report formats) is in [modules.md](modules.md).

## Documents and `check`

Templates live in `templates/<lang>/` (`brief.md`, `spec.md`, `plan.md`, `tasks.md`, `decisions.md`, `CLAUDE.md`, `README.md`). Required `## ` headings, in order:

| File | en | tr |
|---|---|---|
| brief | Problem · Users · Success signal · Non-goals · Risks and assumptions · Alternatives · Decision | Sorun · Kullanıcılar · Başarı işareti · Kapsam dışı · Riskler ve varsayımlar · Alternatifler · Karar |
| spec | Overview · Requirements · Non-functional · Open questions | Genel bakış · Gereksinimler · İşlevsel olmayan · Açık sorular |
| plan | Approach · Components · Decisions · Testing · Risks | Yaklaşım · Bileşenler · Kararlar · Test · Riskler |
| tasks | Tasks | Görevler |

Conventions (language-independent tokens):
- Every document's second line is `Status: draft` or `Status: approved` (the word `Status:` is used in both languages).
- Brief Decision section contains one of `go`, `park`, `drop` as a line `Decision: go|park|drop`.
- Requirements are `### R<n> <title>` under Requirements; each has at least one scenario line starting `- WHEN ` with ` THEN ` later on the same line (`- WHEN`/`THEN` are used in both languages).
- Open items are marked `[QUESTION]` anywhere in spec or plan.
- Tasks are `- [ ] T<n> <text>` or `- [x] T<n> <text>` (an optional colon after the id, `T<n>: <text>`, is accepted); optional `[P]` right after the id marks a task that can run in parallel; requirement references are `(R1, R3)` at the end of the line.

`han.py check --project NAME --stage brief|spec|build` rules:
1. `brief`: brief.md exists, has the required headings in order, a `Status:` line and a `Decision:` line.
2. `spec` (full lane): rule 1 passes with `Status: approved` and `Decision: go`; spec.md, plan.md, tasks.md exist with required headings; spec.md has ≥ 1 requirement (`spec.md: no requirements`) and tasks.md has ≥ 1 task (`tasks.md: needs at least one task`), so an untouched template fails; every requirement has ≥ 1 scenario; requirement ids are unique; task ids are unique (duplicate id is an error); a list line starting `- [ ] T` / `- [x] T` that does not parse as a task is a warning; every task reference points to an existing requirement; every requirement is referenced by ≥ 1 task (otherwise a warning, not an error).
3. `build`: full lane → rule 2 passes, spec and plan have `Status: approved`, and contain no `[QUESTION]`; fast lane → brief approved with `Decision: go` and tasks.md exists with ≥ 1 task. Also reports open task count.
Output `{"ok": bool, "errors": [...], "warnings": [...], "open_tasks": n}`; exit 1 when not ok.

## CLI: `tools/han.py`

JSON on stdout for every command except `context`; errors to stderr. Exit 1 on validation failure, 2 on usage/environment errors; I/O errors (`OSError`, including a missing `git` executable) print a clear message and exit 2.

| Command | Behaviour |
|---|---|
| `init` | Create data home; copy `defaults/config.json` and `defaults/plugins.json` if missing; create `projects.json` and `modules.json` as `[]`. Idempotent. |
| `config get [key]` / `config set <key> <value>` | `language` ∈ {en, tr}; `parallel_devices` ∈ {true, false}. Nested keys with dots for policies, e.g. `policies.work.git_email`. |
| `root add --id ID --path PATH --kind personal\|work [--description TEXT]` / `root remove --id ID` / `root list` | Manage roots; `add` expands `~`, normalises the path (`os.path.normpath`), rejects a path that exists but is not a directory (exit 1), requires the parent of the path to exist (creates the root folder itself if missing). |
| `new --name NAME --root ID [--lane full\|fast] [--language en\|tr]` | Refuse if the name exists in projects.json or the folder exists and is non-empty. Create `<root path>/<name>/`, copy templates for the language (fast lane: no spec.md/plan.md), replace `{{name}}`, `{{date}}`, `{{kind}}` placeholders, `git init -b main`, set `user.email` when the policy has `git_email`, register the project with `phase: idea`. Write a minimal `.gitignore` if the project has none (`.DS_Store`, `.env`, `.env.*`, `*.pem`, `*.key`, `__pycache__/`, `node_modules/`, `build/`, `dist/`, `.venv/`, `han/runs/`) and detect platforms once. Print the project entry plus `docs_dir`. |
| `list` | All projects with `phase`, `lane`, `kind`, `path` and `next`. |
| `where [--cwd PATH]` | The project whose path contains cwd (default: current directory), or `null`. |
| `phase --project NAME --set PHASE` | Validate the transition order (backward moves and `parked`/`dropped` allowed; forward moves must not skip a gate: `spec-approved` and `building` require `check` for that stage to pass; `done` requires no open tasks). Updates `updated`. |
| `check --project NAME --stage STAGE` | See above. |
| `plugin add --file PATH` / `plugin remove --name NAME` / `plugin list` | `add` validates one entry (JSON object in the file), sets `added`, replaces an entry with the same name. |
| `platforms --project NAME [--set p1,p2]` | Detect the project's platforms (or store a manual list) and print `{project, platforms, manual}`. See modules.md. |
| `module add --path DIR` / `module list` / `module remove --name NAME` / `module check --name NAME [--report FILE --slot SLOT]` | Module registry in `modules.json`; `add` validates `han-module.json` (exit 1 on errors) and stores it (re-run `add` after updating a module); `list` and `check` flag `stale` modules; `check` re-validates and optionally validates a report. |
| `module select --project NAME --slot SLOT` / `module prefer --project NAME --slot SLOT --name MODULE` | Per-module selection with reasons and per-platform status (`selected`, `ambiguous`, `unavailable`, `none`); `prefer` stores the user's choice in `module_prefs`. |
| `module run --project NAME --slot SLOT --platform P [--artifact TYPE:PATH[:APP_ID]] [--launch-activity A \| --launch-deeplink URL] [--run ID]` | Run the selected module in `han/runs/<run>/<slot>-<platform>/`, validate its report, append to `han/runs/index.jsonl`. Exit 0 pass/ok/skipped, 1 fail (or nothing selected, or ambiguous), 3 blocked or module unavailable/stale. Refusals also print `{"status": "refused", "reason": …}`. |
| `contract validate --contract NAME/v1 --file FILE` | Validate a contract file (`compile-input`, `compile-report`, `verify-input`, `verify-report`). |
| `context [--cwd PATH]` | For the SessionStart hook. Plain text ≤ 2,000 characters. If cwd is inside a project: one line with project name, kind, lane, phase and next step. If plugins are registered: a compact list (`- /cmd — stages — use when …; avoid when …; kinds …; cost …`; `use_when` and `avoid_when` are each clipped to 160 characters individually so every line keeps command, stages, kinds and cost; when the 2,000-character total is reached the list ends with `… N more`) filtered to the project's kind when inside a project. Prints nothing when there is no project and no plugin, and never fails the session: exit 0 on any error, including bad flags. A missing data home or data file is silent (nothing on stderr); other errors, such as invalid JSON, print a message to stderr. |
| `policy --project NAME` | Print the effective policy for the project's kind (used by the build skill before commit and push). |

## Flow

**idea** (`/han:idea [idea text]`): `init` → if roots are placeholders, run the config flow first → interview with one decision per question (AskUserQuestion, multiple choice where possible) until the brief can be written: problem, users, success signal, non-goals, risks, alternatives → ask root (personal or work root) and lane (fast for small, single-sitting work) → `new` → write brief.md from the template → show it → on approval set `Status: approved` and `Decision`, `check --stage brief`, `phase --set brief-approved` (or `parked`/`dropped`). If a registered plugin matches stage `idea` and kind, propose it with its command and cost and run it only if the user agrees.

**spec** (`/han:spec [project]`): resolve project (`where`, else ask) → write spec.md (WHAT only), with `[QUESTION]` markers → ask the open questions one decision at a time, resolve markers → write plan.md (HOW) and tasks.md (ordered; `[P]` for independent tasks; each references requirements) → `check --stage spec` → show summary → on approval set `Status: approved` in spec and plan, `check --stage build`, `phase --set spec-approved`.

**build** (`/han:build [project] [T-ids]`): `check --stage build` must pass → `phase --set building` → group open tasks into waves (all `[P]` tasks of a wave in one message as parallel `han:builder` agents; others in order) → each builder gets the project path, task text, referenced requirements, plan excerpt path and the files it owns → run the project's tests → run selected modules once per build round, in the wave that finishes the last open task (`build.compile`, `build.verify`; see modules.md) → `han:reviewer` reviews the diff against spec and plan (read-only) → send findings to a builder once → mark tasks `[x]`, update spec/plan where the code made a decision, append decisions.md → `policy` → commit with the policy (no AI attribution when false; never push to a public remote for work) → when all tasks are done, `phase --set done` after the user confirms.

**status** (`/han:status`): `list`, show a table and the next step for each active project.

**plugins** (`/han:plugins [list|add <plugin>|remove <name>]`): `add` reads the installed plugin's skill descriptions (the user names it; Claude reads them from the plugin's files), drafts an entry, shows it, writes it to a temp file and runs `plugin add --file` after approval.

**modules** (`/han:modules [list|add <path>|remove <name>|check <name>]`): wraps the `module` commands.

**config** (`/han:config`): show settings, set language, add/remove roots, set policies.

## Agents

- `han:builder` — model `sonnet`, effort `medium`. Tools: Read, Edit, Write, Bash, Grep, Glob. Implements only its task inside the project path, writes or updates tests, runs them, does not commit, does not push, does not edit han/ documents (the coordinator does).
- `han:reviewer` — model `sonnet`, effort `medium`. Tools: Read, Grep, Glob. Read-only review of the change against spec and plan: unmet requirement scenarios, bugs, missing tests, scope creep. Findings ranked, each with file:line and the requirement id.

## Privacy

- No personal data, paths or plugin names in this repository; defaults are placeholders.
- Work projects: no public remote, no AI attribution, nothing from a work project is copied into a personal project or a public repository.
