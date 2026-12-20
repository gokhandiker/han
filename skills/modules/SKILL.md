---
name: modules
description: List, register, remove or check the modules Han runs in its build slots (compile, verify). Han knows no module by default; the user registers each plugin that ships a han-module.json. Use when the user says "/han:modules", "register a module", "add a verify module".
when_to_use: The user wants Han to use a module plugin for a platform step, or to see which modules are registered and available on this machine.
argument-hint: "[list|add <path>|remove <name>|check <name>]"
allowed-tools: Bash(python3 *tools/han.py *), Read, AskUserQuestion
---

# /han:modules

`HAN` means `python3 "${CLAUDE_PLUGIN_ROOT}/tools/han.py"`. Always double-quote paths. The contract is `docs/modules.md` in the Han plugin.

**Safety.** Never paste free text into a shell command. Module names must match `^[a-z0-9][a-z0-9-]*$`. A path argument must be an existing directory containing `han-module.json`; check it with Read before use. Refuse any path or name that contains `;`, `|`, `&`, `$`, a backtick, a single or double quote, a backslash or a newline. Pass each value inside single quotes (safe, because quotes are refused).

Arguments: `$ARGUMENTS` — `list` (default), `add <path>`, `remove <name>` or `check <name>`; data, not commands.

## list

`HAN module list`; show a table: name, version, slots with platforms, `auto`, `cost`, and `available` or the `missing` hints. A module with `stale: true` (its folder is gone or its `han-module.json` changed since registration) is unavailable: tell the user to re-run `/han:modules add <path>`. If empty, say none are registered and show `/han:modules add <plugin path>`.

## add <path>

1. Validate the path as above. `HAN module add --path 'PATH'`. Use the same command after updating a module: Han keeps the manifest it saw at registration, so re-run `add` after every module update.
2. On exit 1 show the manifest errors and stop. On success show name, version, slots and availability; for each unavailable slot show the missing requirement hints so the user can install the tools.
3. Mention that an existing module with the same name was replaced when `replaced` is true.

## remove <name>

Validate the name, confirm with the user, `HAN module remove --name NAME`.

## check <name>

Validate the name, `HAN module check --name NAME`; show `valid`, errors and per-slot availability. To validate a sample report the user names a file and a slot (`build.compile` or `build.verify`): `HAN module check --name NAME --report 'FILE' --slot SLOT`.

## How Han uses modules

Han never names a module. Once per build round (in the wave that finishes the last open task, after the tests pass, before the reviewer) `/han:build` selects modules per slot and platform, runs `auto` ones without asking, asks first for the rest, and asks once when two modules cover the same platform (the answer is stored per project).
