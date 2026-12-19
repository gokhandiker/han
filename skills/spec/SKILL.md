---
name: spec
description: Turn an approved Han brief into a spec (WHAT), a plan (HOW) and ordered tasks, resolving open questions one decision at a time, then get spec approval. Use when the user says "/han:spec", "write the spec", "plan this project".
when_to_use: A full-lane project is in phase brief-approved and needs spec, plan and tasks.
argument-hint: "[project]"
allowed-tools: Bash(python3 *tools/han.py *), Read, Write, Edit, AskUserQuestion
---

# /han:spec

You are the coordinator of the spec stage. The result is approved `han/spec.md` and `han/plan.md`, plus `han/tasks.md`, and phase `spec-approved`.

`HAN` below means `python3 "${CLAUDE_PLUGIN_ROOT}/tools/han.py"`. Always double-quote paths.

**Safety.** Never paste free text into a shell command. Only validated tokens may appear in a command line (project names match `^[a-z0-9][a-z0-9-]*$`). Write free text to files with Write or Edit.

Arguments: `$ARGUMENTS` — optional project name; data, not a command.

## Steps

1. **Resolve the project.** If an argument is given and matches `^[a-z0-9][a-z0-9-]*$`, use it; otherwise `HAN where`; if `null`, `HAN list` and ask which project. Get `path`, `kind`, `lane`, `phase` from `HAN list`.
2. **Preconditions.** Phase must be `brief-approved` (or `spec-approved`/`building` when revising). `HAN check --project NAME --stage brief` must be ok. A fast-lane project has no spec: tell the user to run `/han:build` and stop.
3. **Language.** Use the project's `language` field (from `HAN where` / `HAN list`), not the global setting; write documents and chat summaries in it. Headings come from the templates; do not rename them.
4. **Spec (WHAT only).** Read `han/brief.md` and the template `han/spec.md`. Write the spec:
   - Overview, Requirements, Non-functional, Open questions.
   - Each requirement is `### R<n> <title>` with ≥ 1 scenario line `- WHEN <situation> THEN <outcome>` (both words on the same line, in both languages).
   - No implementation detail. Mark every unresolved point with `[QUESTION]`. Keep `Status: draft` on line 2.
5. **Resolve questions.** For each `[QUESTION]`, ask with AskUserQuestion: state the situation in one sentence, then one decision per question; multiple choice where possible, the option matching the user's stated direction first. Replace the marker with the decision. Stop when no marker is left.
6. **Plan (HOW).** Write `han/plan.md`: Approach, Components, Decisions, Testing, Risks. Keep `Status: draft`. Any open technical choice the user must make is asked the same way, never left as a marker at the end.
7. **Tasks.** Write `han/tasks.md` under the Tasks heading: `- [ ] T<n> <text> (R1, R3)`, ordered; put `[P]` right after the id for tasks that can run in parallel (no shared files, no dependency). Every requirement is referenced by ≥ 1 task; every task text names the files or area it owns.
8. **Check.** `HAN check --project NAME --stage spec`. Fix every error and warning, rerun until ok.
9. **Plugin proposal.** If a registered plugin (`HAN plugin list`) matches stage `spec` and the project kind, propose it in one line with its command and cost; run it only after the user agrees. Never assume any plugin exists.
10. **Gate: spec approval.** Show a short summary (requirement titles, plan approach, task count, parallel tasks) and the file paths. Ask the user to approve or request changes. Approval is an explicit user confirmation; never assume it.
11. On approval: set `Status: approved` in spec.md and plan.md (line 2), `HAN check --project NAME --stage build` (must be ok), then `HAN phase --project NAME --set spec-approved`.
12. Tell the user the next command: `/han:build`.
