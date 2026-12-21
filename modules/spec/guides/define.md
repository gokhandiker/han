# Spec method: define guide

Every `han/...` path in this guide is relative to `docs_dir` (`HAN define report`, or `HAN where`): use absolute paths under it and never write documents under the project path.

You follow this guide after `/han:spec` has resolved the project. `HAN`, `NAME`, the safety rules and the language rule come from the skill that sent you here: never paste free text into a shell command, write free text to files with Write or Edit, write documents in the project's own language, and do not rename template headings.

The result of this guide is an approved spec (WHAT), an approved plan (HOW) and ordered tasks, with the project at stage `spec-approved`. Do not edit the `Status:` line (line 2) of any document: the method module writes `Status: approved` itself when the user's approval passes the gate.

## Preconditions

`HAN define report --name NAME`:
- `lane` must be `standard`. The fast lane has no spec: tell the user to run `/han:build` and stop.
- `stage` must be `brief-approved`. At `idea`, send the user to `/han:idea`. At `spec-approved` the user wants a revision: ask "Reopen the approved spec for changes?" (AskUserQuestion, yes or no) and only on yes reopen with `HAN phase --name NAME --to define:brief-approved --approved` (the documents go back to draft), edit, then approve again at the end.
- `HAN check --name NAME --to brief-approved` must show no errors.

## Steps

1. **Spec (WHAT only).** Read `han/brief.md` and the template `han/spec.md`. Write the spec: Overview, Requirements, Non-functional, Open questions.
   - Each requirement is `### R<n> <title>` with at least one scenario line `- WHEN <situation> THEN <outcome>` (both words on the same line, in both languages). Ids are unique and numbered in order. Each scenario becomes an acceptance item the reviewer checks (`R1.1`, `R1.2`, … in file order).
   - No implementation detail. Mark every unresolved point with `[QUESTION]`.
2. **Resolve the questions.** For each `[QUESTION]`, ask with AskUserQuestion: state the situation in one sentence, then one decision per question; multiple choice where possible, the option matching the user's stated direction first. Replace the marker with the decision. Stop when no marker is left in `han/spec.md` and `han/plan.md`.
3. **Plan (HOW).** Write `han/plan.md`: Approach, Components, Decisions, Testing, Risks. Builders read it in full, so name the project's test command and the layout of the code. Any open technical choice the user must make is asked the same way, never left as a marker at the end.
4. **Tasks.** Write `han/tasks.md` under the Tasks heading: `- [ ] T<n> <text> (R1, R3)`, ordered. Put `[P]` right after the id for tasks that can run in parallel (no shared files, no dependency). Every requirement is referenced by at least one task. Name the files or area each task owns in backticks: the build skill uses them to keep parallel tasks apart.
5. **Dry-run the gate.** `HAN check --name NAME --to spec-approved`.
   - Fix every error. An unresolved `[QUESTION]` is an error: approval covers the final text. Warnings count too: an unreferenced requirement must be resolved before approval.
   - Any error other than `approval by the user is required` is yours to fix; run the check again.
6. **Plugin proposal.** If a registered plugin (`HAN plugin list`) matches stage `spec` (or `define`) and the project kind, propose it in one line with its command and cost; run it only after the user agrees. Never assume any plugin exists.
7. **Ask for approval.** Show a short summary (requirement titles, plan approach, task count, parallel tasks) with the file paths. Ask the user to approve or request changes. Approval is an explicit user confirmation in this conversation; never assume it, and never pass `--approved` without it.
8. **Approve.** `HAN phase --name NAME --to define:spec-approved --approved`. Then `HAN check --name NAME --to build` must pass; if it does not, fix what it names and say so.
9. **Next step.** Tell the user the `next` command from the result of step 8: `/han:build`.

Keep chat replies short.
