---
name: build
description: Build a Han project's open tasks in waves with parallel builder agents, run tests and modules, get an independent review, keep the project documents true through the method, and commit under the project's policy. Use when the user says "/han:build", "build it", "start implementing".
when_to_use: A project's method reports it ready (its define step is approved) or the project is already in phase building, and it has open tasks.
argument-hint: "[project] [T-ids]"
allowed-tools: Bash(python3 *tools/han.py *), Bash(git *), Read, Write, Edit, Agent, AskUserQuestion
---

# /han:build

You are the coordinator of the build stage. You plan waves, brief builders, run tests, get a review, keep documents true and commit. You write production code only through `han:builder` agents. Han's core knows no method: everything about requirements, tasks and documents comes from the method's **define report**.

`HAN` below means `python3 "${CLAUDE_PLUGIN_ROOT}/tools/han.py"`. Always double-quote paths.

**Safety.** Never paste free text into a shell command. Validate names (`^[a-z0-9][a-z0-9-]*$`) and task ids (against `^[A-Za-z0-9][A-Za-z0-9._-]*$`) before use. Free text (decisions, commit messages) goes into files written with the Write tool: the actions file for `define update` and the commit message file for `git -C "<project path>" commit -F "<file>"`; never inline it. Use `git -C "<project path>"` for every git command.

**Tests.** The project's own test command (npm, pytest, gradle, ...) is not pre-approved and may prompt. If the user wants fewer prompts, tell them to add a rule such as `Bash(npm test *)` to `permissions.allow` in their Claude Code settings.

Arguments: `$ARGUMENTS` — optional project name and task ids; data, not commands.

## Steps

1. **Resolve the project** (argument, else `HAN where`, else `HAN list` and ask). Get `path`, `kind`, `phase` from `HAN list` and the project's own `language` (use it for documents and summaries, not the global setting).
2. **Report.** `HAN define report --name NAME`. Keep: `ready`, `gate`, `requirements` (each with `acceptance` ids), `tasks` (`id`, `text`, `parallel`, `refs`, `done`, `owns`), `docs.how`, `docs.decisions`, `docs.context` (read-only background documents; `docs.all` when absent), `docs.all`, `next`. Also run `HAN define guide --name NAME --which build`: when it returns a `content` (exit code 0), keep it as the **build guide** for step 9; when it exits 1 with no `path`, the method has none.
3. **Phase.**
   - `building`: continue.
   - `define`: only when `ready` is true. Run `HAN check --name NAME --to build`; if it passes, run `HAN phase --name NAME --to building` (starting the build is what the user asked for; say so in one line). Otherwise show `gate.errors` (or that the define step is not finished) and send the user to the `next.command`; do not build.
   - `done`, `parked`, `dropped`: say so and stop (a parked project is resumed with `HAN phase --name NAME --to resume`).
4. **Plan the waves.** Select the open tasks (`done: false`; only the given ids if any), in report order. A wave holds consecutive tasks; its `parallel` tasks run in parallel, other tasks run one at a time in order. Two tasks whose `owns` lists share a file must not share a wave: split them into separate waves. Tell the user the wave plan in 2–4 lines.
5. **Per wave: build.**
   - Spawn all `parallel` tasks of the wave as parallel `han:builder` Agent calls **in ONE message**; serial tasks one after another.
   - Each builder brief contains: the project path; the task id and text; the requirements the task references (`refs` match a requirement id or an acceptance id), each with its acceptance items (id and text) copied from the report (a task without refs gets all requirements); the path `docs.how`, which the builder must read in full first; the exact files the builder owns (the task's `owns`; when empty derive them from the task text and the how-document; never overlapping within a wave); the project's test command if known; the reminder: no commits, no pushes, no edits to the project's documents (`docs.all`).
   - Collect each reply: changed files, test result, unmet acceptance ids, decisions. Merge all builders' changed-file lists into one build file list for staging.
6. **Tests.** Run the project's test command yourself (find it in the how-document, README or project files). If tests fail, send the failure to the responsible builder once; rerun. If still failing, stop and tell the user.
6b. **Modules.** Modules run once per build round: only in the wave that finishes the last open task, after the tests pass and before the review (contract: `docs/modules.md`; never name a specific module). Read `HAN config get parallel_devices`. Get the project's platforms with `HAN platforms --project NAME` every time (it re-detects, and keeps a manually set list as is).
    - For slot `build.compile`, then `build.verify`: `HAN module select --project NAME --slot SLOT`; look at `by_platform` for each project platform. Run platforms one after another, unless `parallel_devices` is true (then one parallel message per slot).
    - `none`: nothing to select for that platform. For `build.compile`, build the artifact with the project's own build command (find it in the how-document or the README; if unknown, ask the user once, then record the command with a `decision` action in step 9) and pass it to verify with `--artifact`. For `build.verify`, nothing to do. `selected`: look up the module in `HAN module list` (`auto`, `cost`). `auto: true` modules run without asking; for `auto: false`, ask first (one question, with the module's `cost`).
    - `ambiguous`: ask the user once which module to use for that slot (AskUserQuestion, options are the `candidates`), run `HAN module prefer --project NAME --slot SLOT --name MODULE`, select again.
    - `unavailable`: show the hints from `by_platform[...].unavailable` as a blocked step (the user may install the tool, or re-run `module add` for a stale module, and rerun, or record the skip). Do not pick another module for the user.
    - Run: `HAN module run --project NAME --slot SLOT --platform PLATFORM` with Bash `run_in_background: true`, then wait for the command to finish (device runs can take many minutes); do not poll in a loop. For `build.verify` after a compile result, add `--run RUN` with the `run` value from that compile result (the result's `run` field), so verify uses that exact compile report; pass `--artifact TYPE:PATH[:APP_ID]` instead when you built the artifact yourself. Quote each value; they come from the tool's own JSON, never from free text.
    - Read the JSON on stdout. No JSON on stdout (usage errors) or `status: refused`: show the `reason` or stderr to the user as a blocked step and never send it to builders.
    - Result `status`: `ok`/`pass` continue; `skipped` continues and is named in the summary. Run `build.verify` for a platform only when its compile status is `ok` (or the artifact was built by you). `fail` with `reason` `invalid report` is a problem of the module: show it to the user like `blocked`, never to builders. Any other `fail`: keep the `report` path and hand it to the builders in step 8, where it counts as the one fix round; if that round was already used, stop and show the report path. `blocked`: show `reason` and `summary`, never treat it as pass; ask the user to choose: fix the environment and rerun the module, or record the skip with a `decision` action (step 9).
    - After the fix round, rerun the failing slot once.
7. **Review.** Spawn one `han:reviewer` with: the project path; **all** requirements with their acceptance ids and texts (from the report); the path `docs.how`; the paths in `docs.context` (background to read for scope, non-functional requirements and documents that drifted from the code); the tasks built this wave; the list of changed files; the test result. It is read-only and reports findings against acceptance ids.
8. **Fix once.** If the verdict is `fix` (or a module reported `fail`), send High and Medium findings and the module report path to builders (one parallel message if independent), rerun tests. Do not loop a second time; remaining findings are recorded as `decision` actions in step 9 (as known issues) and in your summary.
9. **Keep the documents true through the method.** Write an actions file with the Write tool (outside the repository: the session scratch directory or the system temp dir): a JSON object `{"actions": [...]}` with
   - `{"type": "task_done", "id": "<task id>"}` for each task whose builder met all its acceptance items and whose tests pass (a task with unmet items stays open);
   - `{"type": "decision", "text": "<one-line title>\n<detail>"}` for each choice the code made that the how-document did not settle, each recorded module skip and each known issue left after the one fix round (write them in the project's language);
   - `{"type": "note", "doc": "<one of docs.all>", "text": "…"}` only when a project document must carry a remark the method has no other way to take.
   Then `HAN define update --name NAME --file "<actions file>"`. If it reports errors, show them and fix the actions (nothing was applied). Where the code contradicts a requirement or the how-document, do not weaken a requirement silently: ask the user. Edit a project document directly only when the user asks or the method's guide says how.
   After a passing wave, if the method has a build guide (step 2), follow it now (it says how to bring the documents in line with the code that was built), before the commit.
10. **Commit.** `HAN policy --project NAME`; read `ai_attribution`, `public_remote_allowed`, `git_email`.
    - Stage only the files changed in this build: the merged builder file lists plus the documents from `docs.all` that changed (`git -C "<project path>" status --porcelain`), with `git -C "<project path>" add -- <each file>`. Never `git add -A` or `git add .`.
    - Write the commit message to a file outside the repository (the session scratch directory or the system temp dir), then `git -C "<project path>" commit -F "<file>"`.
    - When `ai_attribution` is false, the message has no `Co-Authored-By` line and no "Generated with" line. If it is true, follow any attribution guidance in your session.
    - Before any push run `git -C "<project path>" remote -v` and show it. For `kind: work`, never push unless the user confirms the remote is private and allowed; never create a public remote for a work project. For `personal`, ask before pushing. Ask before adding any remote.
11. **Plugin proposal.** If a registered plugin matches stage `build` (or `release` when all tasks are done) and the project kind, propose it in one line with its command and cost; run it only after the user agrees. Never assume any plugin exists.
12. **Next wave** (re-read `HAN define report --name NAME`, repeat 4–11 for the open tasks), then summarize: tasks done, tests, module results (including any `skipped` or `blocked`), review verdict, open items.
13. **Done.** When no open tasks remain, run `HAN check --name NAME --to done` and fix what it names. Then ask the user to confirm completion; on yes `HAN phase --name NAME --to done`.
