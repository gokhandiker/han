# Spec method: idea guide

You follow this guide after `/han:idea` has created the project. `HAN`, `NAME` (the project name), the safety rules and the language rule come from the skill that sent you here: never paste free text into a shell command, write free text to files with Write or Edit, write documents in the project's own language, and do not rename template headings.

The result of this guide is an approved brief (`han/brief.md`) with `Decision: go`. In the fast lane it also includes `han/tasks.md`, because the fast lane has no spec stage.

Do not edit the `Status:` line (line 2) of any document: the method module writes `Status: approved` itself when the user's approval passes the gate.

## Steps

1. **Read the template.** Read `han/brief.md` (and `han/tasks.md` in the fast lane). Keep every heading and the second-line `Status: draft`.
2. **Interview.** Fill the brief sections from the idea text and the user's answers: problem, users, success signal, non-goals, risks and assumptions, alternatives.
   - Ask with AskUserQuestion, one decision per question. State the situation in one sentence, then ask one question.
   - Offer multiple choice where possible; put the option that matches the user's stated direction first. Free text is fine when choices would be artificial.
   - `/han:idea` already asked the short scope interview (problem, who, rough size) before creating the project: continue from those answers.
   - Do not ask what the idea text or earlier answers already settle. Stop as soon as every section can be written.
   - If a registered plugin matches stage `idea` (or `define`) and this project kind (`HAN plugin list`), propose it in one line with its command and cost; run it only if the user agrees. Never assume any plugin exists.
3. **Write the brief.** Fill every section. The success signal must be observable and, where possible, measurable (in the fast lane its lines become the acceptance items, one per line). In the Decision section keep a line `Decision: go|park|drop`; write `go` as a proposal.
4. **Fast lane only: write the tasks.** In `han/tasks.md` under the Tasks heading write ordered, small tasks: `- [ ] T<n> <text>`. Put `[P]` right after the id for tasks that can run in parallel (they share no files and no dependency). Name the files or area each task owns in backticks. Tasks reference no requirement ids in this lane.
5. **Dry-run the gate.** `HAN check --name NAME --to brief-approved`.
   - Any error other than `approval by the user is required` is yours to fix: fix it and run the check again.
   - When the only remaining error is the approval message, the documents are ready for the user.
6. **Ask for the decision.** Show a short summary of the brief (and the task list in the fast lane) with the file paths. Ask the user to approve, adjust, park or drop it. Approval is an explicit user confirmation in this conversation; never assume it, and never pass `--approved` without it.
   - **Approve:** `HAN phase --name NAME --to define:brief-approved --approved`. The module marks the documents approved. Keep the `next` object from the result.
   - **Adjust:** change the documents, then repeat from step 5.
   - **Park:** set `Decision: park`, then `HAN phase --name NAME --to parked`.
   - **Drop:** set `Decision: drop`, then `HAN phase --name NAME --to dropped`.
7. **Next step.** Tell the user the `next` command from the result: `/han:spec` in the standard lane, `/han:build` in the fast lane. If a registered plugin matches the next stage and the kind, propose it in one line and ask before running it.

Keep chat replies short.
