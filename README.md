# Han

*Han* is the Turkish word for a caravanserai: a roadside inn where travellers, traders and craftsmen worked under one roof. Han is a Claude Code plugin that gives you one steady workspace for building AI tools and plugins: an idea is defined, approved, built in waves by parallel agents and independently reviewed.

Han 0.7 is a small **core** plus **methods** and **modules**:
- The **core** owns the registry of projects and roots, the phases (`define` → `building` → `done`, plus `parked` and `dropped`), the gates, the build flow, the policies and the session hook. It knows no document format.
- A **method** decides how a project is *defined*: the interview, the documents, the human approvals. Two methods ship built in: `spec` (the default: brief, spec, plan and tasks, or brief and tasks in its fast lane) and `quick` (one scope file with a goal, acceptance items and tasks). You can add your own method as a module.
- **Modules** fill other slots of the flow, such as compiling and verifying on a platform.
- **Memory and places** (0.6) follow you across folders: register the places Claude is opened in, keep lessons in one local store in the data home (common, personal, work, per place), and every session starts with an index of what applies there. Han never writes into a place's folder. See [docs/memory.md](docs/memory.md).

- **Intent** (0.7): a session is not always a project. Han starts every session as a conversation and only moves to research, a task or a project when that is what you ask for. See [How a session starts](#how-a-session-starts).

Han is deliberately small. It ships with no knowledge of any other plugin; you register the ones you want and Han proposes them at the right stage.

## Install

```
/plugin marketplace add gokhandiker/han
/plugin install han@han
```

For a local checkout, use the folder path instead of `gokhandiker/han`. Requires Python 3.10 or newer (standard library only).

## First run

1. `/han:config` — set the language, your project roots (one for personal projects, one for work projects) and, if you like, the default method.
2. `/han:idea "a rough idea"` — Han helps you choose a method, creates the project and follows the method's guide: interview, first documents, first approval.

## How a session starts

The session hook gives Claude a short guide, in every folder. There is no menu and no mode to pick; Claude reads the intent from what you write:

| You want to | What happens |
|---|---|
| Talk: ideas, brainstorming, questions (default) | A conversation. No project, document or file is created. |
| Research or learn | Your `research` or `learn` route is used for a real investigation; quick questions are just answered. |
| Do a task in existing code | Your `task` route is used if there is one. No Han project is needed. |
| Build a project | `/han:idea`, only when you clearly ask. It starts from what the conversation already settled. |

When a talk reaches something worth keeping, Claude offers once to save it as a note or turn it into a project.

A **route** is your own choice of command for a kind of job. Set defaults for every folder, and override them per place with `/han:yer`:

```
han.py config set routes.research '/example:explore'     (null removes it)
han.py config set intent_guide false                     (switches the guide off)
```

## The flow

```
/han:idea ──► define (method-owned stages, human approvals) ──► /han:build ──► done
/han:spec ─── the rest of the define work, for methods that have more of it
```

- **Define** belongs to the method. In the `spec` method: idea → *brief approved* → *spec approved* (fast lane: idea → *brief approved*, with the tasks written before the approval). In the `quick` method: draft → *approved*, in one step with one document.
- **Gates.** Before every approval Han does a dry run (`check --to …`): the method lists what is wrong; when only the user's approval is missing, Han asks you, and only your explicit yes lets it run `phase … --approved`. The method writes the approved status itself.
- **Build** reads the method's report: open tasks run in waves (independent tasks as parallel `han:builder` agents; tasks that touch the same files are never in one wave), then the project's tests, then build modules, then one read-only `han:reviewer` that checks every acceptance item, one round of fixes, the documents are updated through the method and the work is committed under the project's policy. When every task is done and you confirm, the project is `done`.

## Use Han on an existing project

Han can adopt a folder where it is, instead of creating an empty one. By default the Han documents are kept **outside** the project, in a workspace of their own, so the repo stays untouched.

```
/han:idea            (inside a git work tree that is not a Han project: choose "Adopt this folder")
han.py adopt --path <dir> --name <name> [--root ID | --kind personal|work] [--method M] [--lane L] [--language en|tr] [--git-init]
```

- The folder must be a git work tree (`--git-init` runs `git init` and changes nothing else), must not be `/`, your home folder, a configured root or a registered project (or inside or around one), and must not have a `han/` folder yet.
- The kind comes from the root that contains the folder, else from `--kind`. Method policies apply as for new projects.
- **Outside (default).** The documents live in `<workspaces_dir>/<name>/han/` (default `~/.han/workspaces/<name>/`, a git repo of its own; set the folder with `han.py config set workspaces_dir <abs path>`). Han writes nothing into the project: no `han/`, no `CLAUDE.md` or `.gitignore` change, and git only when you pass `--git-init`. `/han:build` commits the code in the project and the document changes in the workspace, separately; neither is pushed. The workspace must not exist non-empty; a failed adopt removes it.
- **Inside (`--docs inside`).** What Han touches: a new `han/` folder (the method's documents, with a "Current state" section the idea guide fills from the README, layout, build and test setup and earlier cycles), a marked block in `CLAUDE.md` (`<!-- han:start -->` … `<!-- han:end -->`; the file is created when missing, an existing block is replaced), and a marked block in `.gitignore` that ignores `han/runs/`. `README.md` is never written. `user.email` is never set; if the policy's `git_email` differs from the repository's effective one, `adopt` prints a warning. On any failure Han rolls back and restores both files byte for byte.
- `/han:build` in an adopted project works on a branch `han/<project>-c<cycle>` when you are on the repo's default branch, and never pushes.
- `han.py detach --name <name>` unregisters the project. For an inside project it also removes the two blocks (`CLAUDE.md` is deleted only if Han created it and nothing else is in it). The documents stay where they are (`han/` or the workspace, whose path is printed). To adopt the same folder again later, move or remove those documents first (`adopt` refuses a non-empty workspace or an existing `han/`).

### Work cycles

`done` is final for a cycle, not for the project. In a `done` or `dropped` project (adopted or not), start the next cycle with `/han:idea` ("start a new cycle") or:

```
han.py cycle --name <name> --title <slug>
```

The current method documents move to `han/archive/<date>-<slug>/` (in the workspace for outside projects), the method scaffolds a fresh set (aware of the archives), the phase is `define` again and the cycle counter goes up; `han list` shows `cycle` and a `cycles` history. The decisions file, `han/runs/` and earlier archives stay where they are. If the new scaffold fails, the moves are rolled back.

## Methods

| Method | Lanes | Documents | Use for |
|---|---|---|---|
| `spec` (default) | `standard`, `fast` | brief, spec, plan, tasks, decisions under `han/` | Work that deserves a design: requirements with scenarios, a plan, ordered tasks |
| `quick` | `standard` | `han/scope.md`: goal, acceptance items, tasks, notes | Small work done in one sitting |

Choose at creation: `/han:idea` lists the methods and recommends the default (`default_method` setting); it offers `quick` when the work is clearly small. A project keeps its method for life. A method is a module in the `define` slot, so you can write your own, register it with `/han:modules add <path>` and make it the default; the contract is [docs/define.md](docs/define.md). Built-in methods can be switched off with `/han:modules disable <name>` (a disabled method cannot be chosen for new projects).

## Commands

| Command | Purpose |
|---|---|
| `/han:idea [idea]` | Choose method and lane, create the project (or adopt this folder, or start a new cycle), follow the method's idea guide to the first approval |
| `/han:spec [project]` | Follow the method's define guide (for `spec`: spec, plan, tasks and their approval) |
| `/han:build [project] [T-ids]` | Build open tasks in waves, test, review, commit |
| `/han:status` | All projects, phases, stages, cycles and next steps |
| `/han:yer [add\|list\|here]` | Register places (folders Claude is opened in) with their domain and routes; show the current place |
| `/han:bilgi <question>\|add\|review` | Ask, add and check Han memory notes |
| `/han:hasat` | Harvest Claude Code's auto-memory into Han memory, one approved decision at a time |
| `/han:config` | Language, default method, roots, policies, built-in modules, detaching a project |
| `/han:plugins [list\|add\|remove]` | Register other plugins Han may propose |
| `/han:modules [list\|add\|remove\|check\|disable\|enable]` | Register modules, switch built-ins off and on |

## Documents

The documents of a project belong to its method and live under `han/`; Han lists them in the project's `CLAUDE.md`. Templates exist in English and Turkish; the language comes from settings when the project is created.

- `spec`: `brief.md`, `spec.md`, `plan.md`, `tasks.md`, `decisions.md`. Line 2 of every document is `Status: draft` or `Status: approved` (written by the method at the gate, never by hand). Requirements are `### R<n> <title>` with scenarios `- WHEN … THEN …`; open items are `[QUESTION]` and none may remain at approval or build; tasks are `- [ ] T<n> [P] <text> (R1, R3)`.
- `quick`: `scope.md` with `## Goal`, `## Acceptance` (`- A1: …`), `## Tasks` (`- [ ] T1 [P] … (A1)`) and `## Notes`.

Documents are living: each build round updates them through the method (tasks ticked, decisions recorded), and the `spec` method's build guide also brings the plan and spec text in line with the code that was built (never the `Status:` lines).

## Connecting other plugins

Han has no built-in plugin list. Register any installed plugin:

```
/han:plugins add <plugin>
```

Han reads the plugin's description, drafts an entry (command, stages, when to use, when to avoid, project kinds, cost) and writes it after you approve. An entry looks like:

```json
{
  "name": "example",
  "command": "/example:run",
  "summary": "What it does, one sentence.",
  "stages": ["define", "build", "release"],
  "use_when": "Concrete trigger.",
  "avoid_when": "When not to use it.",
  "kinds": ["personal", "work"],
  "cost": "low | medium | high"
}
```

Han proposes a plugin only when its stage matches the project's phase (`define` covers every step of the define phase, whatever the method) and its kinds include the project kind, states the command and cost in one line, and runs it only after you agree. The session start hook adds registered plugins to context.

## Modules

Platform-specific steps (compiling for a platform, verifying the result on a device or emulator) are not part of Han's core. They live in **modules**: ordinary Claude Code plugins that ship a `han-module.json` manifest and fill a **slot** of the flow. Three slots have a contract: `define` (methods, above), `build.compile` and `build.verify`; others are reserved. Han knows no module by default and talks to modules only through JSON files.

Register one from a local plugin folder:

```
/han:modules add <plugin path>
```

Or, for a module plugin installed through a marketplace, by its id (`<name>@<marketplace>`; see below):

```
/han:modules add <name>@<marketplace>
```

Han validates the manifest and shows what the module needs on this machine (a missing tool makes it *unavailable*, with a hint, not invalid). `/han:modules list` shows every module's slots and availability; `check` and `remove` work by name. Han keeps the manifest it saw at registration, so re-run `/han:modules add <plugin path>` after updating a module (a changed or missing module shows as stale and is refused until then).

**How selection works.** Han detects each project's platforms from its files (`android`, `ios`, `web`, `cli`, `library`; `desktop` is never detected and can only be set by hand with `platforms --set`). For a slot, a module is selected when it fills that slot, supports one of the project's platforms, allows the project's kind and OS, and has everything it needs installed. If two modules cover the same platform, Han asks once and remembers the answer per project. Modules marked `auto` run without asking; others ask first.

**When a module runs.** Once per build round: in the wave that finishes the last open task, after the tests pass and before the reviewer, `/han:build` runs `build.compile` and then `build.verify` for each project platform, one platform after another (set `parallel_devices` to `true` in settings to run them in parallel). Each run writes its input, output and logs to `han/runs/<time>/<slot>-<platform>/` in the project (git-ignored).

**`fail` versus `blocked`.** `fail` means the project itself failed (the build broke, the app crashed): the report goes back to the builders as the build's one fix round. `blocked` means the environment could not do the check (no device, tool timed out): Han shows the reason and never counts it as a pass; you choose between fixing the environment and rerunning, or recording the skip as a decision.

Module authors: see [docs/modules.md](docs/modules.md) for the manifest and the report formats, and validate sample reports with `han.py contract validate`.

### Module plugins from a marketplace

A marketplace can offer Han modules as ordinary plugins. The convention is one line in the plugin's `marketplace.json` entry: `"category": "han-module"` (or the keyword `"han-module"`). `/han:modules list` and `/han:modules discover` then show, from the marketplaces you have added to Claude Code, which plugins are *available* to install and which installed ones are not yet registered with Han. `/han:modules add <name>@<marketplace>` registers an installed plugin by id; unlike a path registration it follows plugin updates (the install folder changes on every version), and shows as stale only if the plugin is uninstalled or its new manifest is invalid. Han names no plugin or marketplace; `gokhandiker/han-marketplace` is one example source (`claude plugin marketplace add gokhandiker/han-marketplace`). Han only reads Claude Code's plugin files (`CLAUDE_CONFIG_DIR`, default `~/.claude`) and never installs anything itself.

## Settings and policies

`~/.han/config.json`:

- `language`: `en` or `tr`.
- `default_method`: the method `/han:idea` recommends and `new` uses by default (`spec` out of the box).
- `intent_guide`: `true` by default; the session-start guide above.
- `routes`: default routes (job → text) for every folder; a place's own route for the same job wins.
- `parallel_devices`: `false` by default; `true` runs module steps for several platforms in parallel.
- `roots`: folders where projects are created, each with a kind (`personal` or `work`).
- `policies.<kind>`: `public_remote_allowed`, `ai_attribution`, `git_email`.

Defaults: personal projects may use a public remote, work projects may not. Neither adds AI attribution to commits. If `git_email` is set, new projects get it as repo-local `user.email`. Nothing from a work project is copied into a personal project or a public repository. Han always asks before pushing anywhere.

## Data home

```
~/.han/                 (override with HAN_HOME)
  config.json  plugins.json  modules.json  projects.json

<root>/<project>/
  CLAUDE.md  README.md
  han/…            the method's documents (spec: brief, spec, plan, tasks, decisions; quick: scope)
  han/archive/     earlier work cycles: <date>-<slug>/ with that cycle's documents
  han/runs/        define and module runs (git-ignored)
```

This repository holds no personal data: paths, roots and registered plugins live only in the data home.

## Permissions

To reduce prompts, you can allow Han's own paths and tool in your Claude Code settings:

```json
{
  "permissions": {
    "allow": [
      "Read(~/.han/**)",
      "Write(~/.han/**)",
      "Edit(~/.han/**)",
      "Bash(python3 */tools/han.py *)"
    ]
  }
}
```

The Bash pattern is `*/tools/han.py` and not `*/han/tools/han.py` because an installed plugin does not live in a folder called `han`: it sits at `<marketplace>/<plugin>/<version>/tools/han.py` in the plugin cache. Your project's own test command (npm, pytest, gradle, ...) is not covered by these rules; `/han:build` may prompt for it. Add a rule such as `Bash(npm test *)` to pre-approve it.

**Outside documents need one rule.** Claude Code checks writes outside the working folder against `Edit` rules, and a plugin cannot grant them. For adopted projects with outside documents add this once to your settings (use your `workspaces_dir` if you changed it):

```json
{"permissions": {"allow": ["Edit(~/.han/workspaces/**)"]}}
```

## Tests

```
python3 -m unittest discover -s tools
python3 -m unittest discover -s modules/spec/tests
python3 -m unittest discover -s modules/quick/tests
```

## Migrating from Han 0.5

Nothing to do. Memory and places are new and off until used: `places.json` and `memory/` appear in the data home when you register a place or add a note, and the session hook adds an index line block only when there is something to show. Add company and system terms to `memory/work-terms.txt` before writing common notes.

## Migrating from Han 0.4

Nothing to do. Entries without `cycle` are read as cycle 1. Methods that implement their own scaffold may ignore the two optional scaffold fields `existing` and `archives` (see [docs/define.md](docs/define.md)).

## Migrating from Han 0.2

- Existing projects keep working: an entry without a `method` is read as the `spec` method, its old phase becomes the stage (`idea`, `brief-approved`, `spec-approved`) and the `full` lane is called `standard`. Your documents are untouched.
- `phase --set X` is gone. Use `phase --name N --to define:<stage>|building|done|parked|dropped|resume [--approved]`. Old values map to: `idea` → `define:idea`, `brief-approved` → `define:brief-approved`, `spec-approved` → `define:spec-approved`, `building` → `building`.
- `check --stage brief|spec|build` is now `check --to brief-approved|spec-approved|build` (the old option still works for this release and prints a deprecation note). A gate for an approval stage fails with `approval by the user is required` until the user has approved: skills ask, then pass `--approved`.
- The `Status:` lines of the spec method's documents are written by the method at the gate; do not edit them by hand.
- The lane `full` is `standard` now (`new --lane full` is not accepted by methods; `standard` and `fast` are).
- Plugin entries with stages `idea` or `spec` still work (the `spec` method declares them); prefer `define`.
- Fast-lane projects (brief and tasks, no spec) need a non-empty success signal in the brief before `done`: the fast lane takes its acceptance items from it, and the build gate refuses an empty one.
- An open `[QUESTION]` in the spec or plan now blocks the approval of the spec stage too (before it was a warning there and an error only at build).
- A project whose method names no decisions document gets `han/decisions.md` from the core; `docs.all` of the spec method now lists `han/method.json`.

## License

MIT. See [LICENSE](LICENSE).
