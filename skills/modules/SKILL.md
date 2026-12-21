---
name: modules
description: List, discover, register, remove, check, disable or enable the modules Han runs: methods (define slot) and build slots (compile, verify). Han ships built-in methods; the user registers every other plugin that ships a han-module.json. Use when the user says "/han:modules", "register a module", "add a verify module".
when_to_use: The user wants Han to use a module plugin for a platform step, or to see which modules are registered and available on this machine.
argument-hint: "[list|discover|add <name@marketplace>|add <path>|remove <name>|check <name>|disable <name>|enable <name>]"
allowed-tools: Bash(python3 *tools/han.py *), Read, AskUserQuestion
---

# /han:modules

`HAN` means `python3 "${CLAUDE_PLUGIN_ROOT}/tools/han.py"`. Always double-quote paths. The contract is `docs/modules.md` in the Han plugin.

**Safety.** Never paste free text into a shell command. Module names must match `^[a-z0-9][a-z0-9-]*$`. A plugin id must match `^[a-z0-9][a-z0-9._-]*@[a-z0-9][a-z0-9._-]*$`. A path argument must be an existing directory containing `han-module.json`; check it with Read before use. Refuse any path or name that contains `;`, `|`, `&`, `$`, a backtick, a single or double quote, a backslash or a newline. Pass each value inside single quotes (safe, because quotes are refused).

Arguments: `$ARGUMENTS` — `list` (default), `discover`, `add <name@marketplace>` or `add <path>`, `remove <name>`, `check <name>`, `disable <name>` or `enable <name>`; data, not commands.

## list

`HAN module list`; show a table: name, version, built-in or registered, slots (a `define` slot is a project method; show its lanes; build slots show platforms), `auto`, `cost`, and `available`, `disabled` or the `missing` hints. A module with `stale: true` (its folder is gone or its `han-module.json` changed since registration) is unavailable: tell the user to re-run `/han:modules add <path>`. A module registered by plugin id (`plugin` in the row) follows plugin updates by itself; if it shows `stale` (plugin uninstalled, or its new manifest invalid), show the reason, which names the fix. If empty, say none are registered and show `/han:modules add <name@marketplace>` or `/han:modules add <plugin path>`.

Then run `HAN module discover` (see below) and add two short lists: "installed, not registered" (`installed` entries with `registered: false`, each with its `add` command; when `registered_by_path` is true say it is registered from a folder and that adding it by id makes it follow plugin updates) and "available in your marketplaces" (`available`, each with its description and `install` command). Leave a list out when it is empty.

## discover

`HAN module discover`: JSON with `installed` (installed plugins that ship a `han-module.json`, with `registered`) and `available` (entries of your marketplaces tagged with category or keyword `han-module` that are not installed). Show both as in `list`. To install an available one, show its `install` command for the user to run (never run it yourself), then `/han:modules add <id>`.

## add <name@marketplace> or <path>

1. If the argument matches the plugin id pattern, `HAN module add --plugin 'ID'`; the plugin must already be installed (exit 2 with the `claude plugin install` hint otherwise). Otherwise validate it as a path: `HAN module add --path 'PATH'`. A plugin registered by id follows its updates; a path registration keeps the manifest it saw, so re-run `add --path` after every update of that module.
2. On exit 1 show the manifest errors and stop. On success show name, version, slots and availability; for each unavailable slot show the missing requirement hints so the user can install the tools.
3. Mention that an existing module with the same name was replaced when `replaced` is true.

## remove <name>

Validate the name, confirm with the user, `HAN module remove --name NAME`. A built-in module cannot be removed: use `disable` (the default method cannot be disabled: change `default_method` first). A registered entry that shadows a built-in of the same name can be removed with the same command.

## check <name>

Validate the name, `HAN module check --name NAME`; show `valid`, errors and per-slot availability. To validate a sample report the user names a file and a slot (`build.compile` or `build.verify`): `HAN module check --name NAME --report 'FILE' --slot SLOT`.

## disable <name> / enable <name>

Built-in modules only (`builtin: true` in the list). Validate the name, then `HAN module disable --name NAME` or `HAN module enable --name NAME`. A disabled method cannot be chosen for new projects, and existing projects that use it are refused with a hint until it is enabled. The default method cannot be disabled (`/han:config` changes it).

## How Han uses modules

Han never names a module in its core. A module in the `define` slot is a **method**: it owns a project's documents, interview guides and approvals (`docs/define.md`); the project's method is chosen when `/han:idea` creates it. Modules in the build slots work like this: once per build round (in the wave that finishes the last open task, after the tests pass, before the reviewer) `/han:build` selects modules per slot and platform, runs `auto` ones without asking, asks first for the rest, and asks once when two modules cover the same platform (the answer is stored per project).
