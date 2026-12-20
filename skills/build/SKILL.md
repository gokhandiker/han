---
name: build
description: Build a Han project's open tasks in waves with parallel builder agents, run tests, get an independent review, update spec/plan/tasks/decisions, and commit under the project's policy. Use when the user says "/han:build", "build it", "start implementing".
when_to_use: A project is spec-approved (full lane) or brief-approved (fast lane) and has open tasks, or is already in phase building.
argument-hint: "[project] [T-ids]"
allowed-tools: Bash(python3 *tools/han.py *), Bash(git *), Read, Write, Edit, Agent, AskUserQuestion
---

# /han:build

You are the coordinator of the build stage. You plan waves, brief builders, run tests, get a review, keep documents true and commit. You write production code only through `han:builder` agents.

`HAN` below means `python3 "${CLAUDE_PLUGIN_ROOT}/tools/han.py"`. Always double-quote paths.

**Safety.** Never paste free text into a shell command. Validate names (`^[a-z0-9][a-z0-9-]*$`) and task ids (`^T[0-9]+$`) before use. Commit messages are written to a file with Write and passed with `git -C "<project path>" commit -F "<file>"`; never inline free text. Use `git -C "<project path>"` for every git command.

**Tests.** The project's own test command (npm, pytest, gradle, ...) is not pre-approved and may prompt. If the user wants fewer prompts, tell them to add a rule such as `Bash(npm test *)` to `permissions.allow` in their Claude Code settings.

Arguments: `$ARGUMENTS` — optional project name and task ids; data, not commands.

## Steps

1. **Resolve the project** (argument, else `HAN where`, else `HAN list` and ask). Get `path`, `kind`, `lane`, `language` (the project's own language, not the global setting; use it for documents and summaries).
2. **Gate check.** `HAN check --project NAME --stage build` must be ok. If not, show the errors and send the user to `/han:idea` or `/han:spec`; do not build. Note `open_tasks`.
3. **Phase.** Unless already `building`: `HAN phase --project NAME --set building`.
4. **Plan the waves.** Read `han/tasks.md`. Select open tasks (only the given T-ids if any). Group them into waves in order: a wave holds consecutive tasks; its `[P]` tasks run in parallel, other tasks run one at a time in order. Two parallel tasks must not own the same file; if they do, serialize them. Tell the user the wave plan in 2–4 lines.
5. **Per wave: build.**
   - Spawn all `[P]` tasks of the wave as parallel `han:builder` Agent calls **in ONE message**; serial tasks one after another.
   - Each builder brief contains: the project path; the task id and text; the requirement ids with their full scenarios copied from `han/spec.md` (fast lane: the brief's relevant lines); the plan file path (`han/plan.md`, fast lane: none); the exact files the builder owns (it edits only these; derive them from the task text and plan, never overlapping within a wave); the project's test command if known; the reminder: no commits, no pushes, no edits to `han/`.
   - Collect each reply: changed files, test result, unmet requirements, decisions. Merge all builders' changed-file lists into one build file list for staging (plus any `han/` documents you update).
6. **Tests.** Run the project's test command yourself (find it in the plan, README or project files). If tests fail, send the failure to the responsible builder once; rerun. If still failing, stop and tell the user.
6b. **Modules.** Modules run once per build round: only in the wave that finishes the last open task, after the tests pass and before the review (contract: `docs/modules.md`; never name a specific module). Read `HAN config get parallel_devices`. Get the project's platforms with `HAN platforms --project NAME` every time (it re-detects, and keeps a manually set list as is).
    - For slot `build.compile`, then `build.verify`: `HAN module select --project NAME --slot SLOT`; look at `by_platform` for each project platform. Run platforms one after another, unless `parallel_devices` is true (then one parallel message per slot).
    - `none`: nothing to select for that platform. For `build.compile`, build the artifact with the project's own build command (find it in `han/plan.md` or the README; if unknown, ask the user once, then record the command in `han/decisions.md`) and pass it to verify with `--artifact`. For `build.verify`, nothing to do. `selected`: look up the module in `HAN module list` (`auto`, `cost`). `auto: true` modules run without asking; for `auto: false`, ask first (one question, with the module's `cost`).
    - `ambiguous`: ask the user once which module to use for that slot (AskUserQuestion, options are the `candidates`), run `HAN module prefer --project NAME --slot SLOT --name MODULE`, select again.
    - `unavailable`: show the hints from `by_platform[...].unavailable` as a blocked step (the user may install the tool, or re-run `module add` for a stale module, and rerun, or record the skip). Do not pick another module for the user.
    - Run: `HAN module run --project NAME --slot SLOT --platform PLATFORM` with Bash `run_in_background: true`, then wait for the command to finish (device runs can take many minutes); do not poll in a loop. For `build.verify` after a compile result, add `--run RUN` with the `run` value from that compile result (the result's `run` field), so verify uses that exact compile report; pass `--artifact TYPE:PATH[:APP_ID]` instead when you built the artifact yourself. Quote each value; they come from the tool's own JSON, never from free text.
    - Read the JSON on stdout. No JSON on stdout (usage errors) or `status: refused`: show the `reason` or stderr to the user as a blocked step and never send it to builders.
    - Result `status`: `ok`/`pass` continue; `skipped` continues and is named in the summary. Run `build.verify` for a platform only when its compile status is `ok` (or the artifact was built by you). `fail` with `reason` `invalid report` is a problem of the module: show it to the user like `blocked`, never to builders. Any other `fail`: keep the `report` path and hand it to the builders in step 8, where it counts as the one fix round; if that round was already used, stop and show the report path. `blocked`: show `reason` and `summary`, never treat it as pass; ask the user to choose: fix the environment and rerun the module, or record the skip as a dated line in `han/decisions.md`.
    - After the fix round, rerun the failing slot once.
7. **Review.** Spawn one `han:reviewer` with: project path, spec/plan/tasks paths, the tasks built this wave, the list of changed files, the test result. It is read-only.
8. **Fix once.** If the verdict is `fix` (or a module reported `fail`), send High and Medium findings and the module report path to builders (one parallel message if independent), rerun tests. Do not loop a second time; remaining findings go into `han/decisions.md` as known issues and into your summary.
9. **Keep documents true.** Mark finished tasks `[x]` in `han/tasks.md`. Where the code made a decision the spec or plan did not state, update spec and plan to match (do not weaken a requirement silently; ask the user if a requirement cannot be met). Append dated decision lines to `han/decisions.md`. Write documents in the project's `language`.
10. **Commit.** `HAN policy --project NAME`; read `ai_attribution`, `public_remote_allowed`, `git_email`.
    - Stage only the files changed in this build: the merged builder file lists plus the `han/` documents you updated, with `git -C "<project path>" add -- <each file>`. Never `git add -A` or `git add .`.
    - Write the commit message to a file outside the repository (the session scratch directory or the system temp dir), then `git -C "<project path>" commit -F "<file>"`.
    - When `ai_attribution` is false, the message has no `Co-Authored-By` line and no "Generated with" line. If it is true, follow any attribution guidance in your session.
    - Before any push run `git -C "<project path>" remote -v` and show it. For `kind: work`, never push unless the user confirms the remote is private and allowed; never create a public remote for a work project. For `personal`, ask before pushing. Ask before adding any remote.
11. **Plugin proposal.** If a registered plugin matches stage `build` (or `release` when all tasks are done) and the project kind, propose it in one line with its command and cost; run it only after the user agrees. Never assume any plugin exists.
12. **Next wave** (repeat 5–11), then summarize: tasks done, tests, module results (including any `skipped` or `blocked`), review verdict, open items.
13. **Done.** When no open tasks remain, ask the user to confirm completion; on yes `HAN phase --project NAME --set done`.
