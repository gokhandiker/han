---
name: spec
description: Continue a Han project's define step by following its method's define guide (the guide says which documents to write and what to approve). Use when the user says "/han:spec", "write the spec", "plan this project".
when_to_use: A project in phase define has finished its first approval and its method has a define guide for the remaining define work.
argument-hint: "[project]"
allowed-tools: Bash(python3 *tools/han.py *), Read, Write, Edit, AskUserQuestion
---

# /han:spec

You are the coordinator of the define step after the first approval. Han's core knows no method: the project's method module owns the documents and the approvals, and it tells you how in its **define guide**.

`HAN` below means `python3 "${CLAUDE_PLUGIN_ROOT}/tools/han.py"`. Always double-quote paths.

**Safety.** Never paste free text into a shell command. Only validated tokens may appear in a command line (project names match `^[a-z0-9][a-z0-9-]*$`). Write free text to files with Write or Edit.

Arguments: `$ARGUMENTS` — optional project name; data, not a command.

## Steps

1. **Resolve the project.** If an argument is given and matches `^[a-z0-9][a-z0-9-]*$`, use it; otherwise `HAN where`; if `null`, `HAN list` and ask which project. Use the project's own `language` for documents and summaries.
2. **State.** `HAN define report --name NAME`. Note `method`, `stage`, `ready` and `next`. If the phase is not `define` (see `HAN list`), say so and stop (a project that is `building` goes on with `/han:build`; a revision is the guide's business, so only a `define` project or a user asking to reopen continues).
3. **Guide.** `HAN define guide --name NAME --which define`.
   - When the method has no define guide (`path` is null, exit 1), say that the method has no separate define step. If `ready` is true, point to `/han:build`; otherwise point to the `next.command` of the report (usually `/han:idea`). Stop.
   - **Documents folder.** Every `han/...` path in a method guide is relative to `docs_dir` (from `HAN define report` / `HAN define guide`): use absolute paths under it and never write documents under the project path (outside documents live in a separate workspace).
   - Otherwise read the content and follow it step by step. Its rules are binding, with these constants from this skill: the safety rules above, the project's own language, and no approval without the user's explicit confirmation in this conversation.
4. **Next step.** Tell the user the command from the `next` object of the last result.

Keep chat replies short.
