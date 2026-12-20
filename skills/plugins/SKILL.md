---
name: plugins
description: List, add or remove the plugins Han may propose at each stage. Han knows no plugin by default; the user registers each one. Use when the user says "/han:plugins", "connect a plugin to han", "register plugin".
when_to_use: The user wants Han to know about another installed plugin, or to review which plugins are registered.
argument-hint: "[list|add <plugin>|remove <name>]"
allowed-tools: Bash(python3 *tools/han.py *), Read, Write, Glob, Grep, AskUserQuestion
---

# /han:plugins

`HAN` means `python3 "${CLAUDE_PLUGIN_ROOT}/tools/han.py"`. Always double-quote paths.

**Safety.** Never paste free text into a shell command. Names must match `^[a-z0-9][a-z0-9-]*$`. Entry content is written to a file with the Write tool, never inlined.

Arguments: `$ARGUMENTS` — `list` (default), `add <plugin>`, or `remove <name>`; data, not commands.

## list

`HAN plugin list`; show a table: name, command, stages, kinds, cost, use when / avoid when. If empty, say none are registered and how to add one.

## add <plugin>

1. The user names an installed plugin. Validate the name. Find its files with Glob/Grep: installed plugins live in `~/.claude/plugins/cache/<marketplace>/<plugin>/<version>/`, or in the local directory path of a directory marketplace (shown by `/plugin`). Read its `.claude-plugin/plugin.json` and the `description` in the frontmatter of each `skills/*/SKILL.md`. If you cannot find it, ask where it is; do not guess.
2. Pick the one entry point Han should propose (its main command, form `/plugin:skill` or `/skill`). Ask when several fit.
3. Draft one entry: `name`, `command`, `summary` (one sentence), `stages` (⊆ define, build, release plus the stage names the registered methods declare, `idea` and `spec` for the built-in spec method; `define` means any step while a project is in its define phase, whatever its method; `idea` and `spec` are older, narrower names for the first and the later define work), `use_when` (concrete trigger), `avoid_when`, `kinds` (⊆ personal, work), `cost` (low, medium or high). Ask about `kinds` explicitly when the plugin may send data outside the machine: a work project must not use it unless the user says so. Ask about `cost` and `stages` when the descriptions do not settle them.
4. Show the draft. After the user approves, write it as a JSON object with Write to a temp file (use the session scratch directory or the system temp dir), then `HAN plugin add --file "PATH"`. Report the result of the command.

## remove <name>

Validate the name, confirm with the user, `HAN plugin remove --name NAME`.

## How Han uses entries

Han proposes a registered plugin only when its stage matches the project's current phase and stage (`define` and `building`, with the method's own steps shown in the project line) and its `kinds` include the project kind, in one line with command and cost, and runs it only after the user agrees. The session start hook lists registered plugins in context.
