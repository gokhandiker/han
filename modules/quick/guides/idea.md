# Quick method: idea guide

Every `han/...` path in this guide is relative to `docs_dir` (`HAN define report`, or `HAN where`): use absolute paths under it and never write documents under the project path.

You follow this guide after `/han:idea` has created the project. `HAN`, `NAME` (the project name), the safety rules and the language rule come from the skill that sent you here: never paste free text into a shell command, write free text to files with Write or Edit, write documents in the project's own language, and do not rename template headings.

The quick method has one document, `han/scope.md`, and one approval: this guide writes the scope and gets it approved. There is no separate define step. Do not edit the `Status:` line (line 2): the method module writes `Status: approved` itself when the user's approval passes the gate.

## Steps

0. **Existing project.** If the project was adopted or this is a later cycle, the scaffold wrote a `## Current state` section in the scope (the scaffold request had `existing: true`; `HAN list` shows `adopted` and `cycle`). Before the interview read, from the project folder (`path` in `HAN where`; the code lives there), the project's README, its top-level layout, its build and test setup, and every folder listed under `han/archive/` (earlier cycles' documents). Write "Current state" from what you read into the document under the documents folder (`docs_dir` in `HAN where`; with outside documents it is a workspace, not the project: read code from the project, write documents only there), with file references (`path` or `path:line`); keep it factual and short. The interview is about **this cycle's change**, not the whole product: ask only what the change needs, and treat the current state as known.
1. **Read the template.** Read `han/scope.md`. Keep every heading and the second-line `Status: draft`.
2. **Interview, briefly.** Ask only what you need to write the goal, the acceptance items and the tasks. Use AskUserQuestion, one decision per question: state the situation in one sentence, then ask one question; multiple choice where possible, the option matching the user's stated direction first. `/han:idea` already asked the short scope interview (problem, who, rough size) before creating the project: continue from those answers. Do not ask what the idea text or earlier answers already settle. If the work turns out to be large or unclear, say so and offer to start over with a method that has a spec stage.
3. **Write the scope.**
   - **Goal:** one short paragraph: what the work achieves and for whom.
   - **Acceptance:** one line per observable outcome: `- A1: <outcome>`, ids in order. Each item becomes something the reviewer checks.
   - **Tasks:** ordered, small, each finishable and testable on its own: `- [ ] T<n> <text> (A1, A2)`. Put `[P]` right after the id for tasks that can run in parallel (no shared files, no dependency). Name the files or area each task owns in backticks. Every task references at least one acceptance item and every acceptance item is referenced by a task.
   - **Notes:** leave empty; Han appends decisions there.
4. **Dry-run the gate.** `HAN check --name NAME --to approved`.
   - Any error other than `approval by the user is required` is yours to fix; run the check again.
   - When only the approval message remains, the scope is ready for the user.
5. **Plugin proposal.** If a registered plugin (`HAN plugin list`) matches stage `define` (or `idea`) and the project kind, propose it in one line with its command and cost; run it only after the user agrees. Never assume any plugin exists.
6. **Ask for approval.** Show a short summary (goal, acceptance items, task count, parallel tasks) with the file path. Ask the user to approve, adjust, park or drop it. Approval is an explicit user confirmation in this conversation; never assume it, and never pass `--approved` without it.
   - **Approve:** `HAN phase --name NAME --to define:approved --approved`. Keep the `next` object from the result.
   - **Adjust:** change the scope, then repeat from step 4.
   - **Park:** `HAN phase --name NAME --to parked`. **Drop:** `HAN phase --name NAME --to dropped`.
7. **Next step.** Tell the user the `next` command from the result: `/han:build`.

Keep chat replies short.
