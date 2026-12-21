# Han modules

Han's core knows the phases (`define` → `building` → `done`) and the gates; how a project is *defined* is a **method module** in the `define` slot (see [define.md](define.md)). Everything platform- or tool-specific lives in further **modules**: small, separate Claude Code plugins that fill a **slot** of the flow and talk to Han only through files. Han never names a third-party module; the user installs and registers the ones they want. Han's own built-in methods (`spec`, `quick`) are modules too and are registered automatically.

This file is the contract for module authors and for Han's own code. Version: modules contract v1 (Han 0.2, unchanged in 0.3 and 0.4, which adds registration by plugin id and `module discover`; the `define` slot is specified in [define.md](define.md)).

## Concepts

- **Slot**: a point in the flow where a module can run. A slot has a fixed input and output contract.
- **Module**: a plugin that ships a `han-module.json` manifest at its plugin root, declaring the slots it fills, the platforms it supports, what it needs on the machine, and how to run it.
- **Platform**: what a project builds for: `android`, `ios`, `web`, `desktop`, `cli`, `library`. A project can have several.
- **Advisory plugins** (`plugins.json`, stage-level proposals that need the user's yes) stay as they are. Modules are different: they are bound to a slot and a contract, and Han can run low-risk ones automatically.

## Slots (v1)

| Slot | When it runs | Input → output contract |
|---|---|---|
| `define` | creating a project and every define step, gate, report and update of it | `define-*/v1` actions, see [define.md](define.md) |
| `build.compile` | once per build round: in the wave that finishes the last open task, after tests pass, before the reviewer | `compile-input/v1` → `compile-report/v1` |
| `build.verify` | right after `build.compile` in that same step (or directly, with a given artifact) | `verify-input/v1` → `verify-report/v1` |
| `build.precheck` | before the reviewer | reserved (contract in a later version) |
| `build.review` | replaces or adds to the default reviewer | reserved |
| `idea.research` | during the first define step | reserved |
| `release.deliver` | after `done` | reserved |

Reserved slots may already be declared by modules; Han ignores them until their contract exists. When a slot has no selected module, Han uses its own default (for `build.compile`/`build.verify`: nothing beyond the project's tests).

## Manifest: `han-module.json`

```json
{
  "schema": 1,
  "name": "example-verify",
  "version": "0.1.0",
  "summary": "One sentence.",
  "slots": [
    {
      "slot": "build.verify",
      "platforms": ["android"],
      "os": ["darwin", "linux"],
      "requires": [
        {"bin": "adb", "hint": "Install Android platform-tools"},
        {"bin": "emulator", "sdk_subdir": "emulator", "hint": "Install the Android Emulator"}
      ],
      "entry": {"type": "cli", "argv": ["python3", "${MODULE_ROOT}/tools/example.py", "han-verify", "--input", "{input}", "--output", "{output}"]},
      "timeout_s": 1800,
      "auto": true,
      "cost": "medium",
      "kinds": ["personal", "work"]
    }
  ]
}
```

- `name` `^[a-z0-9][a-z0-9-]*$`; `version` semver; `schema` must be `1`.
- Unknown keys are rejected in the manifest, in slot entries, in `entry` and in `requires[]` (a typo must not pass silently).
- `platforms` ⊆ known platforms; `os` ⊆ {darwin, linux, windows} (omit = any).
- A manifest may not declare the same `(slot, platform)` pair in two entries; use one entry per slot and platform. Han carries the entry that selection chose into `module run`, so selection and run can never use different entries.
- `requires[]`: `bin` is looked up on `PATH`; when `sdk_subdir` is set, also in `$ANDROID_HOME/<sdk_subdir>`, `$ANDROID_SDK_ROOT/<sdk_subdir>` and `~/Library/Android/sdk/<sdk_subdir>` (darwin). A missing requirement makes the module **unavailable** on this machine (shown with the hint), not invalid.
- `entry.type`: `cli` (v1 supports only `cli`). `argv` is a list, run without a shell, cwd = project path. `argv[0]` must be a bare command name (no `/`, looked up on `PATH`) or start with `${MODULE_ROOT}/` (no `..`); an absolute or relative path to a program elsewhere is invalid. `${MODULE_ROOT}` (the module's plugin root as registered), `{input}` and `{output}` (absolute file paths) are replaced at run time in a single pass, so a path that itself contains `{output}` is never rewritten. Any other placeholder is invalid.
- `auto`: when true, Han runs the module without asking (it must not touch anything outside its own data, the device/emulator and the run folder). When false, Han asks first.
- `kinds` optional (default both); optional `roots`: list of Han root ids the module is limited to.
- Han stores the manifest at `module add` time. A module registered with `--path`: after you update it (new version, changed manifest), **re-run `module add`**; a module registered with `--plugin` follows updates by itself (see Registry). A registered module whose folder is gone or whose `han-module.json` differs from the stored copy is **stale**; `module list`/`check` show `stale: true`, selection treats it as unavailable and `module run` refuses it with exit 3 and a hint to re-run `module add`.

## Contracts

All contract files are JSON objects with `"contract": "<name>/v1"`.

**`compile-input/v1`**: `{contract, project, platform, out_dir, variant|null}`
**`compile-report/v1`**: `{contract, status: ok|fail|blocked|skipped, platform, artifacts: [{type: apk|aab|app|ipa|url|dir|file, path, app_id|null}], log|null, summary}`. `status: ok` needs at least one artifact. Artifact paths must be absolute but need not be inside `out_dir` (they usually point at the project's own build output); `log` must be inside `out_dir`.

**`verify-input/v1`**:
```json
{"contract": "verify-input/v1", "project": "/abs/project", "platform": "android",
 "out_dir": "/abs/project/han/runs/<run>/build.verify-android",
 "artifacts": [{"type": "apk", "path": "/abs/app-debug.apk", "app_id": "com.example.app"}],
 "launch": {"activity": null, "deeplink": null},
 "settle_s": 5}
```
**`verify-report/v1`**:
```json
{"contract": "verify-report/v1", "status": "pass", "platform": "android",
 "device": {"id": "emulator-5556", "name": "Small_Phone_API_35", "os_version": "15"},
 "steps": [{"name": "install", "status": "pass", "detail": "…", "duration_s": 12.3}],
 "screenshots": ["/abs/…/launch.png"],
 "crashes": [{"type": "crash", "process": "com.example.app", "summary": "java.lang.IllegalStateException: …"}],
 "log": "/abs/…/module.log",
 "summary": "Installed, launched, no crash or ANR in 5 s."}
```
- `status`: `pass` (everything worked, no crash/ANR), `fail` (the app failed: install rejected, launch failed, crash or ANR), `blocked` (the environment could not be prepared: no device, emulator would not boot, lock held by someone else), `skipped` (nothing to do for this input).
- Step `status`: `pass` | `warn` | `fail` | `blocked` | `skipped`.
- A report with `status: pass` must have at least one step, no `fail`/`blocked` step and an empty `crashes` list; otherwise it is invalid (and counts as `fail`, "invalid report").
- `screenshots` and `log` are absolute paths inside `out_dir`; the `artifacts` of an input contract are the only paths allowed outside it.
- Module CLI exit codes: `0` pass/ok, `1` fail, `3` blocked, `2` usage error. Han trusts the report file over the exit code; a missing or invalid report counts as `fail` with reason "invalid report".

## Platform detection

`han.py platforms --project NAME [--set p1,p2]` detects platforms from files (the project root and up to three folder levels below it, skipping `node_modules`, `build`, `.git`, `.gradle`, `Pods`, `.venv`, `venv`, `target`, `dist`, `DerivedData`, `.dart_tool`, `vendor`) and stores them as `platforms` in the project entry; `--set` overrides and marks `platforms_manual: true` so detection never overwrites it.

| Platform | Signal |
|---|---|
| android | `AndroidManifest.xml`, or a `build.gradle(.kts)` containing `com.android.application` / `com.android.library` |
| ios | `*.xcodeproj`, `*.xcworkspace`, or `Package.swift` with an `.iOS(` platform declaration |
| web | `package.json` with one of: react, vue, svelte, next, vite, angular, astro |
| cli / library | `pyproject.toml`, `setup.py`, `go.mod`, `Cargo.toml` (`cli` if it declares an entry point/binary, else `library`) |
| desktop | never detected; set it by hand with `--set` |

## Selection

`han.py module select --project NAME --slot SLOT` evaluates every registered module and prints, per module and slot entry (`index` = position in the module's `slots`): `selected: true|false`, `platforms` it would run for, and `reasons` (`slot mismatch`, `no common platform`, `kind not allowed`, `root not allowed`, `os not supported`, `missing requirement: adb (hint)`, `stale module: …`, `contract not supported yet`). `by_platform` gives, per project platform, `status` (`selected`, `ambiguous`, `unavailable`, `none`), the chosen `module` and `entry` index, the `candidates`, and for `unavailable` the `unavailable` list with each module's missing hints. Rules:
1. Slot equal, slot contract known.
2. Platform intersection with the project's `platforms` non-empty.
3. Project kind in `kinds`; project root in `roots` if given.
4. Current OS in `os` if given; all `requires` found.
5. If two modules cover the same platform for the same slot: the project's preference `module_prefs[slot]` (ordered names) decides. The first preferred name that is a candidate for that platform is the choice; if it is unavailable the platform result is `unavailable` with its missing hint, Han never silently switches to another module. Without a matching preference, unavailable modules do not count toward ambiguity: one available candidate is selected, two or more are `ambiguous` and Han asks the user once, then stores the answer with `module prefer --project NAME --slot SLOT --name MODULE`.

## Running

`han.py module run --project NAME --slot SLOT --platform P [--run RUN] [--artifact TYPE:PATH[:APP_ID]] [--launch-activity A | --launch-deeplink URL]`:
1. Re-runs selection and uses the entry it chose. Refuses with exit 1 when no module is selected for P or the choice is ambiguous, and with exit 3 when the chosen module is unavailable, stale or its root is missing (hint: re-run `module add`). A refusal also prints `{"status": "refused", "reason": "…", …}` on stdout; exit codes are unchanged. Usage errors (exit 2) print no JSON.
2. Creates `<project>/han/runs/<run>/<slot>-<platform>/` (`<run>` = `--run`, else `YYYYMMDD-HHMMSS`), writes `input.json` (contract above). For `build.verify` the artifact comes from `--artifact`, else from the compile report: with `--run RUN` only from `runs/RUN/build.compile-<platform>/output.json` (missing → refusal); without `--run` only from the newest run folder whose name starts with `YYYYMMDD-HHMMSS` and that has that file. Verify then writes into that same run folder. The report must have status `ok` and artifacts.
3. Runs `entry.argv` with placeholders replaced, no shell, cwd = project, in its own process group, with `timeout_s`. On timeout Han sends SIGTERM to the group, waits 5 s, then SIGKILL (→ `blocked` with reason "timeout"). If Han itself receives SIGTERM or SIGINT it stops the module's group the same way before exiting.
4. Validates `output.json` against the contract; prints `{module, slot, platform, status, summary, report, exit_code}`.
5. Records the run in `<project>/han/runs/index.jsonl`.

Runs for different platforms are sequential by default (devices are memory-heavy); config `parallel_devices: true` lets the build skill run them in parallel. The build skill starts `module run` as a background Bash command and waits for it to finish, because device runs can outlast a foreground command's time limit.

`han/runs/` is in the project `.gitignore` written by `new`.

## Registry and conformance

- `han.py module add --path PLUGIN_DIR` validates `han-module.json`, stores the module and its root in `<data home>/modules.json` (replacing the same name). Re-run it after updating a module.
- `han.py module add --plugin NAME@MARKETPLACE` registers a plugin installed through Claude Code. Han reads `<claude config dir>/plugins/installed_plugins.json` (the config dir is `CLAUDE_CONFIG_DIR`, else `~/.claude`), takes the `user`-scope install (else the first one), validates `han-module.json` in its `installPath` exactly like `--path`, and stores `"plugin": "NAME@MARKETPLACE"` with the resolved root. A plugin that is not installed, or has no valid `han-module.json`, is refused with exit 2 and the hint `claude plugin install <id>`. `--path` and `--plugin` are mutually exclusive.
- **Plugin entries follow updates.** Installed plugins live in a versioned folder (`…/cache/<marketplace>/<plugin>/<version>/`) that changes on every update. Whenever Han loads modules, it re-resolves each plugin entry's current install path. If the path or manifest changed and the new manifest validates (same module name), Han refreshes the entry (root, version, summary, manifest, `refreshed` date) and saves it. If the plugin is uninstalled, or the new manifest is invalid, the entry is stale with a reason naming the plugin id and the fix (`claude plugin install <id>`, then `/han:modules add <id>`); a later valid install heals it. Entries added with `--path` are never refreshed: they go stale on change and need `module add` again.
- `han.py module discover` prints `{"installed": […], "available": […]}`. `installed`: installed plugins whose install path has a `han-module.json`, each with `id`, `version`, `registered`, `add` (`/han:modules add --plugin <id>`) and, when the same module is registered from a folder, `registered_by_path: true` (adding it by id switches it to follow plugin updates). `available`: entries of the marketplace catalogues cloned under `<claude config dir>/plugins/marketplaces/<marketplace>/.claude-plugin/marketplace.json` that are tagged as modules and not installed, each with `id` (`name@marketplace`), `description` and `install` (`claude plugin install <id> --scope user`). Missing or oddly shaped files are skipped. Han names no plugin or marketplace.
- **Marketplace convention.** A marketplace that offers Han modules tags each such plugin with `"category": "han-module"` or the keyword `"han-module"` in its `marketplace.json` entry; that is all `discover` looks for. `module list` shows availability per slot on this machine and `stale`; `module remove --name NAME`. Han validates every registry entry when it loads `modules.json` (invalid → exit 2 naming the entry; `add` and `remove` still work so you can repair it).
- `han.py module check --name NAME [--report FILE --slot SLOT]` validates the manifest again, reports requirement availability, and when `--report` is given validates that file against the slot's output contract. Module authors run it in their own tests against sample reports.
- `han.py contract validate --contract NAME/v1 --file FILE` validates any contract file.

## Gate

The build skill runs the selected modules **once per build round**: in the wave that finishes the last open task, after the tests pass and before the reviewer. For each platform it runs `build.compile` then `build.verify`; verify is skipped for a platform whose compile status is not `ok`. When `build.compile` selects nothing for a platform, the skill builds the artifact with the project's own build command (from the method's how-document or the README; asked once and recorded as a `decision` update if unknown) and passes `--artifact` to verify. `fail` goes back to builders with the report as the round's one fix round, except `fail` with reason `invalid report`, which is a module problem and is shown to the user like `blocked`. `blocked`, a refusal, or output without JSON is shown to the user with the reason; Han never treats it as pass. The user chooses: fix the environment and rerun, or record the skip as a `decision` update (`define update`). `skipped` results are mentioned in the build summary.

## Writing a module

1. A normal Claude Code plugin (its own commands and agents are fine) plus `han-module.json` at the plugin root.
2. A CLI subcommand that reads the input contract file and writes the output contract file; exit codes as above; never writes outside `out_dir` and its own data home.
3. Works standalone without Han: Han is one caller, not a requirement.
4. Tests include `han.py contract validate` (or an equivalent schema check) on a sample report.
