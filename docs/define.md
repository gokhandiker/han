# Han core and the define slot

Han's core knows no method. How a project is defined (interview, brief, spec, plan, tasks, or anything else) belongs to a **method module** in the `define` slot. The core talks to it only through the files and commands below, exactly like `build.compile`/`build.verify` modules (`docs/modules.md`). Han ships two built-in method modules under `modules/`: `spec` (the original spec-driven method, the default) and `quick` (one scope file with acceptance items and tasks). Built-ins use only this contract; the core has no code specific to them.

Version: define contract v1 (Han 0.3; optional request field `docs_base` and optional scaffold fields `existing` and `archives` added in 0.5).

## Rules for the core

- No method vocabulary in `tools/han.py`: no requirement/task line formats, no document names (brief, spec, plan, tasks), no `[QUESTION]`, no `WHEN/THEN`. A test greps for these.
- The core stores only: project phase, the method module name, the method's current `stage` (opaque string from the module) and the lane (opaque string from the module).
- Exactly one method module per project, chosen at `new` (`--method NAME`, default config `default_method`, initially `spec`) and stored in the project entry as `method`. Changing it later is refused (would orphan documents).

## Lifecycle (core)

Phases: `define` → `building` → `done`, plus `parked` and `dropped` from any non-final phase (and back from `parked` to the phase it left).
- `done` and `dropped` end a **cycle**, not the project: `cycle --name N --title SLUG` archives the method's documents and starts a new `define` phase (see Cycles below). `phase` itself never leaves a final phase.
- `define` has method-owned stages (e.g. `idea`, `brief-approved`, `spec-approved` for the spec method; `draft`, `approved` for quick). The core moves between them only by asking the module (`gate`), never by its own rules.
- `define → building` requires the module report `ready: true` and a passing `gate --to build`.
- `building → done` requires `ready: true`, every task `done: true`, and a passing `gate --to done`.
- Lanes (e.g. the spec method's fast lane) are the module's: `new --lane X` passes X to `scaffold`; the module validates it.

## Manifest

A method module's `han-module.json` has a slot entry with `slot: "define"`; `platforms` must be absent (define is platform-independent); `os`, `requires`, `kinds`, `roots`, `auto`, `cost`, `timeout_s` as in modules.md. Extra keys for define entries:

```json
{
  "slot": "define",
  "entry": {"type": "cli", "argv": ["python3", "${MODULE_ROOT}/tools/method.py", "{action}", "--project", "{project}", "--input", "{input}", "--output", "{output}"]},
  "guides": {"idea": "${MODULE_ROOT}/guides/idea.md", "define": "${MODULE_ROOT}/guides/define.md", "build": "${MODULE_ROOT}/guides/build.md"},
  "plugin_stages": ["idea", "spec"],
  "docs_base": true,
  "lanes": ["standard", "fast"],
  "default_lane": "standard",
  "timeout_s": 60
}
```
- New placeholders for define entries: `{action}` (one of `scaffold`, `report`, `gate`, `update`) and `{project}` (absolute project path). Single-pass substitution as in modules.md.
- `guides`: markdown instruction files (paths must resolve inside the module root). Han's `/han:idea` and `/han:spec` skills read the project's method guide and follow it; the guide tells the model which method documents to write and which method CLI actions to call. A method without a `define` guide has only `idea`. The optional `build` guide tells `/han:build` how to keep the method's documents true to the built code; the skill reads it with `define guide --which build` and follows it after each passing wave (a method without one gets no document updates beyond `define update`).
- `docs_base` (optional boolean, default false): the method honours `docs_base` in every request. Han refuses `adopt --docs outside` (and `cycle` for outside projects) for a method without it, and checks after every scaffold that nothing new appeared at the top level of the project folder (anything that did is removed and the command fails). Both built-in methods set it.
- `plugin_stages` (optional, list of stage names, default empty): extra stage names a plugin entry may target (`plugin add` accepts the core's `define`, `build`, `release` plus the names every registered or built-in method declares here). Han's context hook and skills still match plugins by phase and stage as before.

## Actions

All JSON files carry `"contract"`. Every request (`scaffold`, `report`, `gate`, `update`) may also carry `docs_base`: an absolute path, the folder that holds the project's `han/` documents. `project` stays the code folder (the module's working directory and the `{project}` placeholder). `docs_base` equals `project` for projects whose documents live inside, and is a separate workspace folder for adopted projects with outside documents. A module reads and writes its documents (and every path it reports in `files`, `docs.*`) relative to `docs_base`, which defaults to `project` when the field is absent, so modules written before 0.5 keep working for inside projects. The core always sends it, validates reported paths against it, and keeps `han/runs/` and `han/archive/` there too. The core writes `input.json`, runs the entry, validates `output.json`. Exit codes 0 ok, 1 gate refused / invalid input, 2 usage, 3 blocked. Run folder: `<docs_base>/han/runs/<ts>/define-<action>/` (gitignored; `docs_base` is the project folder for inside projects), not indexed in `index.jsonl` for `report`.

**scaffold** — input `define-scaffold/v1` `{contract, project, name, language, lane, kind[, existing][, archives]}` → output `define-scaffold-result/v1` `{contract, status: ok|fail, files: [relative paths written], stage, lane, summary}`. Writes the method's documents into the project. The core verifies that every declared file exists and is inside the project (relative, no `..`, no symlink out) and refuses the result otherwise; it cleans up the project folder it created. Optional input fields (absent for `new`): `existing: true` says the project already had a life before this scaffold (it was adopted with `adopt`, or this is a later cycle): the method may add a section describing the current state of the project, and must not assume an empty folder. `archives` (list of project-relative folders, for example `han/archive/2026-01-02-first`, newest last) names the archived earlier cycles; present only with `cycle`. A module that ignores both stays valid. Requests may gain further optional keys in later versions; a method must ignore keys it does not know. For a new cycle the core has moved the method's documents (everything in `docs.all` under `han/` except the decisions document, which stays project-level and continuous) before calling `scaffold`; the method must therefore accept an existing decisions document and must not overwrite it.

The core writes `.gitignore`, project `CLAUDE.md` and `README.md` itself from core templates that refer to `docs` from the report instead of fixed names.

**report** — input `define-report-request/v1` `{contract, project}` → output `define-report/v1`:
```json
{"contract": "define-report/v1", "method": "spec", "stage": "spec-approved", "stages": ["idea", "brief-approved", "spec-approved"],
 "lane": "standard", "ready": true,
 "gate": {"ok": true, "errors": [], "warnings": [], "open_items": 0},
 "requirements": [{"id": "R1", "title": "…", "acceptance": [{"id": "R1.1", "text": "WHEN … THEN …"}]}],
 "tasks": [{"id": "T1", "text": "…", "parallel": true, "refs": ["R1"], "done": false, "owns": ["src/x.py"]}],
 "docs": {"how": "han/plan.md", "decisions": "han/decisions.md", "context": ["han/brief.md", "han/spec.md"], "all": ["han/brief.md", "han/spec.md", "han/plan.md", "han/tasks.md", "han/decisions.md"]},
 "next": {"text": "Run /han:build", "command": "/han:build"},
 "status_line": "spec approved, 2/5 tasks done"}
```
- `requirements[].acceptance[].id` required when requirements are present (the reviewer checks against them). A method may return zero requirements only when `ready` is false.
- `docs.how` is the prose plan builders read in full. `docs.context` (optional, default = `docs.all`) lists read-only background documents: the reviewer reads them for the scope, the non-functional requirements and for documents that drifted from the code (builders are not required to). `docs.decisions` is where build decisions are appended. All paths relative to the project, inside it.
- `docs.decisions` null, or equal to `docs.how` (a method whose decisions log is its how-document, like `quick`'s single file), means the core keeps the decisions: `new` creates `han/decisions.md` (a title line only), `define report` then shows `docs.decisions: "han/decisions.md"` and adds it to `docs.all`, and `define update` applies `decision` actions to it itself (appends `## <date> - <first line>` and the text) while it passes every other action to the module. A method that names its own decisions document gets the `decision` actions as before.
- `tasks[].owns`: files the task is expected to touch (may be empty); used to avoid parallel builders editing the same file.

**gate** — input `define-gate/v1` `{contract, project, to: "<stage>"|"build"|"done", approved_by_user: bool}` → output `define-gate-result/v1` `{contract, ok, errors, warnings, stage}`. For human approval stages the module requires `approved_by_user: true` (the skill asks the user and passes it). Which stages need approval is the module's decision and is trusted: the core cannot tell an approval stage from any other, and passes the flag only from `--approved`. The module records its own stage in its documents; the core mirrors `stage` from the result.

**update** — input `define-update/v1` `{contract, project, actions: [{"type": "task_done", "id": "T1"} | {"type": "task_reopen", "id": "T1"} | {"type": "decision", "text": "…"} | {"type": "note", "doc": "<relative path from docs.all>", "text": "…"}]}` → output `define-update-result/v1` `{contract, ok, applied: n, errors}`.

## Cycles and adoption

- `adopt --path DIR --name N [--root ID | --kind K] [--method M] [--lane L] [--language X] [--git-init] [--docs outside|inside]` registers an existing folder: same method and policy checks as `new`, scaffold request with `existing: true`. With `--docs outside` (the default) the documents go to `<workspaces_dir>/<name>/` (a git repo of its own) and nothing is written into the project; with `--docs inside` the documents go to `han/` in the project plus marked blocks in `CLAUDE.md` and `.gitignore`. Never `README.md`. Rollback on failure. The entry gets `adopted: true`, `cycle: 1`, `cycles: []`, `docs: "outside"|"inside"` and `docs_base`.
- `cycle --name N --title SLUG` (phase `done` or `dropped`; slug `^[a-z0-9][a-z0-9-]{0,40}$`): moves the files of `docs.all` under `han/` (never `han/archive`, `han/runs` or the decisions document) to `han/archive/<date>-<slug>/`, calls `scaffold` with `existing: true` and `archives`, sets `phase: define` and the scaffold's stage, increments `cycle` and appends `{cycle, title, archived_to, started, finished}` to `cycles`. Refuses when the archive folder exists or a file would escape `han/`; rolls the moves back when the scaffold fails.
- `detach --name N` unregisters a project; for an adopted inside project it removes the `CLAUDE.md` and `.gitignore` blocks and leaves `han/`; for an outside project it leaves the workspace and prints its path.

## Core commands (changes)

- `new --name N --root R [--method M] [--lane L] [--language X]` → creates the folder and core files, runs `scaffold`, stores `method`, `stage`, `lane`.
- `phase --name N --to define:<stage>|building|done|parked|dropped|resume [--approved]` → for `define:<stage>`, `building`, `done` calls `gate` (and `report` for the checks above).
- `check --name N [--to T]` → runs `report` (and `gate --to T` when given) and prints the gate; replaces the old `check --stage`. `check --stage` stays as a deprecated alias for one release, mapped to `--to`. The check is a **dry run of the gate** with `approved_by_user: false`: for an approval stage the error `approval by the user is required` is expected and means every other check passed (the guides tell the model to ignore only that error).
- Every command that runs the module (`define …`, `check`, `phase`) refuses with exit 2 and a hint when the project folder is not an existing directory; the core never recreates it.
- `define report` leaves its run folders in `han/runs/<ts>/define-report/`; only the newest 20 are kept.
- `define report|gate|update --name N …` → thin wrappers for skills (update reads actions from `--file`).
- `list`, `where`, `status`, `context` show `phase`, `stage`, `status_line` and `next` from the report (cached in the project entry after each define call; context never runs modules). A building project with no cached `next` shows "Continue building" (`/han:build`); `/han:status` runs `define report` for projects without a cached `status_line`.
- `module disable|enable --name NAME` → built-ins can be disabled; a disabled method cannot be chosen for new projects and existing projects using it are refused with a hint. The current `default_method` cannot be disabled (change it first with `config set default_method`).
- `module remove --name NAME` removes a registered entry; if `modules.json` holds an entry named like a built-in (which makes every load fail with a clash), that entry is removed. A built-in without a registry entry is refused (use `disable`).
- Built-in modules are registered automatically from `${CLAUDE_PLUGIN_ROOT}/modules/*/han-module.json` (marked `builtin: true`), re-validated on every load; a user module with the same name is refused.

## Build skill (method-agnostic)

Reads `define report`; plans waves from `tasks` (open tasks, `parallel` flag, `owns` overlaps forbid sharing a wave); each builder brief gets: its task, the requirement ids in `refs` with their acceptance items, and the path of `docs.how` to read in full; the reviewer gets all requirements with acceptance ids, `docs.how` and `docs.context`; after a passing wave, `define update` marks tasks done and appends decisions, and the method's `build` guide (when it has one) is followed to bring the documents in line with the built code; modules (compile/verify) as before; `phase --to done` at the end.

## Built-in `spec` module

The original method moved verbatim: documents under `han/` (`brief.md`, `spec.md`, `plan.md`, `tasks.md`, `decisions.md`), `Status:`/`Decision:` lines, `### R<n>` with `WHEN … THEN` scenarios (acceptance ids `R<n>.<k>` in order), `[QUESTION]` blocking, task lines `- [ ] T<n> [P] text (R1)`, fast lane (brief + tasks, no spec/plan; `docs.how` = brief), stages `idea → brief-approved → spec-approved`, and all its checks. Its guides contain what `/han:idea` and `/han:spec` used to say about the method, plus a `build` guide (after each passing wave: update plan, spec wording and non-functional numbers to match the built code, never `Status:` lines, tasks only through `define update`). An open `[QUESTION]` is an error for the `spec-approved` gate (approval covers the final text) and for build. The report's `docs.all` includes `han/method.json` (so the build commits it) and `docs.context` is the brief and the spec (the brief only in the fast lane). Approving the fast lane's last stage marks both `brief.md` and `tasks.md` approved. `plugin_stages`: `idea`, `spec`.

## Built-in `quick` module

One file `han/scope.md`:
```
# <name>
Status: draft | approved
## Goal
## Acceptance
- A1: <observable outcome>
## Tasks
- [ ] T1 [P] <text> (A1)
## Notes
```
Stages `draft → approved` (approval needs `approved_by_user`; the module writes `Status: approved`). There is no separate define step: the idea guide writes the scope and gets the approval, and the method ships no `define` guide (`/han:spec` says so). Headings may also be Turkish (`Amaç`, `Kabul`, `Görevler`, `Notlar`). Report: one requirement `GOAL` (title: first line of the goal) whose acceptance items are the `A<n>` lines; tasks parsed like the spec method but referencing `A<n>`; `docs.how` = `docs.decisions` = `han/scope.md`, which the core treats as "no decisions document of its own": it keeps `han/decisions.md` for the project (decisions continue across cycles) and `decision` updates go there (a `note` update appends text to the scope's Notes and accepts only that file; the module's own dated-line `decision` handling remains for standalone use); lanes `["standard"]`, `plugin_stages` `["idea"]`. The headings must appear in order (Goal, Acceptance, Tasks, Notes, in one language); notes are appended at the end of the Notes section. Gate errors (checked at every stage): empty Goal, no acceptance item, no task, a task without a reference or with an unknown one, duplicate ids; `build` and `done` also need `Status: approved`, and `done` fails while tasks are open.
