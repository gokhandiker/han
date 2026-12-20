# Han

*Han* is the Turkish word for a caravanserai: a roadside inn where travellers, traders and craftsmen worked under one roof. Han is a Claude Code plugin that gives you one steady workspace for building AI tools and plugins. An idea becomes a brief, the brief becomes a spec, the spec becomes tasks, and tasks are built and independently reviewed.

Han is deliberately small. It ships with no knowledge of any other plugin; you register the ones you want and Han proposes them at the right stage.

## Install

```
/plugin marketplace add gokhandiker/han
/plugin install han@han
```

For a local checkout, use the folder path instead of `gokhandiker/han`. Requires Python 3.10 or newer (standard library only).

## First run

1. `/han:config` — set the language and your project roots (one for personal projects, one for work projects).
2. `/han:idea "a rough idea"` — Han interviews you, creates the project and writes the brief.

## The flow

```
idea ──► brief ──gate 1──► spec + plan + tasks ──gate 2──► build ──► done
                 │
                 └─ fast lane: brief ──gate 1──► tasks ──► build
```

- **Gate 1: brief approved.** You confirm the brief and its decision (`go`, `park` or `drop`).
- **Gate 2: spec approved.** You confirm spec and plan. Han checks the documents before each gate.
- **Fast lane** is for small work done in one sitting: no spec or plan, just brief and tasks.
- **Build** runs tasks in waves. Independent `[P]` tasks run as parallel `han:builder` agents; then tests, then one `han:reviewer` (read-only), one round of fixes, then documents are updated to match the code and the work is committed.

## Commands

| Command | Purpose |
|---|---|
| `/han:idea [idea]` | Interview, create the project, write and approve the brief |
| `/han:spec [project]` | Write spec (what), plan (how) and tasks; approve |
| `/han:build [project] [T-ids]` | Build open tasks in waves, test, review, commit |
| `/han:status` | All projects, phases and next steps |
| `/han:config` | Language, roots, policies |
| `/han:plugins [list\|add\|remove]` | Register other plugins Han may propose |
| `/han:modules [list\|add\|remove\|check]` | Register modules that fill build slots |

## Documents and conventions

Every project has `han/brief.md`, `han/spec.md`, `han/plan.md`, `han/tasks.md`, `han/decisions.md` (fast lane: no spec or plan). Templates exist in English and Turkish; the language comes from settings.

- Line 2 of every document is `Status: draft` or `Status: approved`.
- The brief's Decision section holds a line `Decision: go`, `park` or `drop`.
- Requirements are `### R<n> <title>`; each has at least one scenario line `- WHEN … THEN …`.
- Open items are marked `[QUESTION]`; none may remain when the spec is approved.
- Tasks are `- [ ] T<n> <text>` (done: `- [x]`). `[P]` after the id marks a parallel task. Requirement references end the line: `(R1, R3)`.

Documents are living: each build round updates spec, plan and tasks to match the code.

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
  "stages": ["idea", "spec", "build", "release"],
  "use_when": "Concrete trigger.",
  "avoid_when": "When not to use it.",
  "kinds": ["personal", "work"],
  "cost": "low | medium | high"
}
```

Han proposes a plugin only when its stage matches the project's phase and its kinds include the project kind, states the command and cost in one line, and runs it only after you agree. The session start hook adds registered plugins to context.

## Modules

Platform-specific steps (compiling for a platform, verifying the result on a device or emulator) are not part of Han's core. They live in **modules**: ordinary Claude Code plugins that ship a `han-module.json` manifest and fill a **slot** of the flow. Today there are two slots with a contract: `build.compile` and `build.verify`; others are reserved. Han knows no module by default and talks to modules only through JSON files.

Register one from a local plugin folder:

```
/han:modules add <plugin path>
```

Han validates the manifest and shows what the module needs on this machine (a missing tool makes it *unavailable*, with a hint, not invalid). `/han:modules list` shows every module's slots and availability; `check` and `remove` work by name. Han keeps the manifest it saw at registration, so re-run `/han:modules add <plugin path>` after updating a module (a changed or missing module shows as stale and is refused until then).

**How selection works.** Han detects each project's platforms from its files (`android`, `ios`, `web`, `cli`, `library`; `desktop` is never detected and can only be set by hand with `platforms --set`). For a slot, a module is selected when it fills that slot, supports one of the project's platforms, allows the project's kind and OS, and has everything it needs installed. If two modules cover the same platform, Han asks once and remembers the answer per project. Modules marked `auto` run without asking; others ask first.

**When a module runs.** Once per build round: in the wave that finishes the last open task, after the tests pass and before the reviewer, `/han:build` runs `build.compile` and then `build.verify` for each project platform, one platform after another (set `parallel_devices` to `true` in settings to run them in parallel). Each run writes its input, output and logs to `han/runs/<time>/<slot>-<platform>/` in the project (git-ignored).

**`fail` versus `blocked`.** `fail` means the project itself failed (the build broke, the app crashed): the report goes back to the builders as the build's one fix round. `blocked` means the environment could not do the check (no device, tool timed out): Han shows the reason and never counts it as a pass; you choose between fixing the environment and rerunning, or recording the skip in `decisions.md`.

Module authors: see [docs/modules.md](docs/modules.md) for the manifest and the report formats, and validate sample reports with `han.py contract validate`.

## Settings and policies

`~/.han/config.json`:

- `language`: `en` or `tr`.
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
  han/brief.md  spec.md  plan.md  tasks.md  decisions.md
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

## Tests

```
python3 -m unittest discover -s tools -p "test_*.py"
```

## License

MIT. See [LICENSE](LICENSE).
