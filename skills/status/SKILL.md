---
name: status
description: Show all Han projects with phase, stage, method, lane, kind and the next step. Use when the user says "/han:status", "what am I working on", "project status".
when_to_use: The user wants an overview of their Han projects or asks what to do next.
allowed-tools: Bash(python3 *tools/han.py list), Bash(python3 *tools/han.py where *), Bash(python3 *tools/han.py define report *), Bash(python3 *tools/han.py module list), Bash(python3 *tools/han.py plugin list), Bash(python3 *tools/han.py config get *), Bash(python3 *tools/han.py place match *), Read
---

# /han:status

`HAN` means `python3 "${CLAUDE_PLUGIN_ROOT}/tools/han.py"`.

1. `HAN list` (JSON). Each entry has `phase` (`define`, `building`, `done`, `parked`, `dropped`), `stage` (the method's own step while the phase is `define`), `method`, `lane`, `status_line` and `next`. If the list is empty, say there are no projects and suggest `/han:idea` (and `/han:config` if roots are not set).
2. Answer in the language of the marked project's `language` field; with no project in focus, use `HAN config get language`. The table may keep each project's own language visible in a column.
3. Show a table: name, kind, method (and lane), cycle number (`cycle`, default 1; add `adopted` when the project was adopted from an existing folder, and where its documents live: `docs` is `inside` or `outside`; for `outside` show `docs_base`), phase (with the stage while in `define`), status line, next step, path. `next` is an object `{text, command}` or null: show its `text` and name its `command`; null means nothing to do. For a `done` or `dropped` project say that `/han:idea` can start a new cycle in it. List active projects first (`define`, `building`), then `done`, `parked` and `dropped`.
   If a project has no `status_line` (nothing cached yet, for example after a migration), run `HAN define report --name NAME` for it (this refreshes the cache), then use `status_line` and `next` from the result.
4. The status line already carries the task counts of the method; do not read any project document. For a project whose method module is missing or disabled, `HAN list` still shows the cached values: say the method is unavailable (see `/han:modules`).
5. Add one short line per project with its `platforms` (from `HAN list`; `-` if none). Then one line on modules: `HAN module list`, each module with its slots and `available` / `unavailable (missing requirement)`; say none are registered if the list is empty.
6. Run `HAN place match` and add one line for the current place: its `place.id` (or "no registered place"), the `domain`, how it matched (`via`: `path`, `remote`, `root` or `none`) and its routes. Say that `/han:yer` registers a place. If the current directory is inside a project (`HAN where`), mark it. End with one line: the single most useful next command (the marked project's `next.command`).
7. If a registered plugin (`HAN plugin list`) matches the phase or stage of the marked project and its kind, mention it in one line with command and cost; do not run it. Never assume any plugin exists.

Read only; change nothing.
