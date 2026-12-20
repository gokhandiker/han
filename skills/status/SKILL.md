---
name: status
description: Show all Han projects with phase, lane, kind and the next step. Use when the user says "/han:status", "what am I working on", "project status".
when_to_use: The user wants an overview of their Han projects or asks what to do next.
allowed-tools: Bash(python3 *tools/han.py *), Read
---

# /han:status

`HAN` means `python3 "${CLAUDE_PLUGIN_ROOT}/tools/han.py"`.

1. `HAN list` (JSON). If it is empty, say there are no projects and suggest `/han:idea` (and `/han:config` if roots are not set).
2. Answer in the language of the marked project's `language` field; with no project in focus, use `HAN config get language`. The table may keep each project's own language visible in a column.
3. Show a table: name, kind, lane, phase, next step, path. List active projects first (idea, brief-approved, spec-approved, building), then done, parked and dropped.
4. For projects in phase `building`, read `han/tasks.md` and add open/total task counts.
5. Add one short line per project with its `platforms` (from `HAN list`; `-` if none). Then one line on modules: `HAN module list`, each module with its slots and `available` / `unavailable (missing requirement)`; say none are registered if the list is empty.
6. If the current directory is inside a project (`HAN where`), mark it. End with one line: the single most useful next command.
7. If a registered plugin (`HAN plugin list`) matches the stage of the marked project and its kind, mention it in one line with command and cost; do not run it. Never assume any plugin exists.

Read only; change nothing.
