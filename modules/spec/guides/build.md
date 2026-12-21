# Spec method: build guide

Every `han/...` path in this guide is relative to `docs_dir` (`HAN define report`, or `HAN where`): use absolute paths under it and never write documents under the project path.

You follow this guide inside `/han:build`, after each wave whose tests and review have passed and before the commit. `HAN`, `NAME`, the safety rules and the language rule come from the skill that sent you here: never paste free text into a shell command, write free text with Write or Edit, and write documents in the project's own language.

The goal: the documents describe the code that was built, not the code that was planned. Do the updates below directly in the documents listed by the report, in the same wave's commit.

## After each passing wave

1. **Plan.** Read the how-document (`han/plan.md`; in the fast lane the brief). Where the built code differs from it (a component named differently, another layout, a changed test command, a dropped or added step), edit that text to match the code. Keep the headings; change only the sentences that became untrue. Settled choices that the plan left open are recorded as `decision` actions, not rewritten into the plan.
2. **Spec.** Read the requirements the wave's tasks reference in `han/spec.md`. If the code delivers a requirement differently from its text (not less: see below), update the requirement's wording and its `WHEN … THEN` scenarios to match what was built. Do not delete a scenario to make a task pass, and do not weaken a requirement silently: if the code does not meet it, the task stays open, or ask the user.
3. **Non-functional and notes.** Update numbers (limits, timings, sizes) in the spec's Non-functional section when the build measured something different.
4. **Tasks.** Mark tasks done only through `define update` (`task_done`); do not edit the checkbox by hand. A task that turned out to need splitting may be reworded or followed by a new `- [ ] T<n>` line (next free number) in the Tasks section, referencing the requirements it serves.
5. **Never touch `Status:` lines** (line 2 of every document): only the method module writes them.
6. **Check.** `HAN check --name NAME` must still show no errors: every task references an existing requirement, every requirement has a scenario, no `[QUESTION]` is open. Fix what it names. An error you cannot fix without changing what the user approved is a question for the user.

Report in one line which documents changed. If nothing differed, say so and change nothing.
