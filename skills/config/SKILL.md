---
name: config
description: Show or change Han settings: output language, default method, session behaviour (intent guide, default routes), project roots (personal and work), built-in modules (disable or enable) and policies (public remote, AI attribution, git email). Use when the user says "/han:config", "set up han", "change language", "add a root".
when_to_use: First run, when roots are still placeholders, or when settings need changing.
argument-hint: "[show]"
allowed-tools: Bash(python3 *tools/han.py *), Read, AskUserQuestion
---

# /han:config

`HAN` means `python3 "${CLAUDE_PLUGIN_ROOT}/tools/han.py"`. Always double-quote paths.

**Safety.** Never paste free text into a shell command. Validate before use: root ids `^[a-z0-9][a-z0-9-]*$`; kind `personal` or `work`; language `en` or `tr`; paths must be plain filesystem paths (no `;`, `|`, `&`, `$`, backticks, quotes or newlines; a leading `~` is fine) and are passed double-quoted. Anything else: ask again.

## Steps

1. `HAN init`, then `HAN config get`, `HAN root list` and `HAN define methods`. Show a compact summary: language, default method (and the other available methods), intent guide (on or off), default routes, roots (id, kind, path), policies per kind, disabled built-in modules.
2. Mark placeholder roots: a root whose path is exactly `~/projects/personal` or `~/projects/work` still holds the default value. Say that real roots are needed before `/han:idea` can create projects.
3. With the argument `show`, stop here.
4. Ask what to change (AskUserQuestion, one decision per question; first option is what the user's request points to, or "set up roots" when placeholders remain):
   - **Language**: `HAN config set language en|tr`.
   - **Default method**: the method new projects use unless `/han:idea` picks another. Show `HAN define methods` (name, summary, lanes, disabled), then `HAN config set default_method NAME` (a registered method that is not disabled; the name matches `^[a-z0-9][a-z0-9-]*$`). Existing projects keep their method.
   - **Intent guide**: the short text every session starts with (talk by default, routes for research and tasks, a project only on request). `HAN config set intent_guide true|false`.
   - **Default routes**: which command to use for which kind of job in every folder; a place's own route for the same job wins (`/han:yer`). `HAN config set routes.JOB 'TEXT'` (JOB matches `^[a-z0-9][a-z0-9-]*$`, for example `research`, `learn`, `task`; TEXT is one line of at most 200 characters without a single quote), and the value `null` removes it. Only add commands the user names.
   - **Built-in modules**: the methods and other modules shipped with Han can be turned off and on: `HAN module disable --name NAME` / `HAN module enable --name NAME` (names from `HAN module list`, `builtin: true`). A disabled method cannot be chosen for new projects, and a project that uses it is refused until it is enabled again. The default method cannot be disabled: change it first. Never disable a module the user did not name.
   - **Roots**: any number of roots per kind is fine (e.g. `personal-ai`, `work-ai`, `work-mobile`). For each, ask the folder path and kind, then `HAN root add --id ID --path 'PATH' --kind personal|work --description "…"` (single quotes around the path; if it contains a `'`, refuse it and ask for another) (description: only a short validated phrase, otherwise omit). To replace a placeholder root, remove it first (`HAN root remove --id personal` / `--id work`; allowed because no project uses it), then `HAN root add` the real root: `root add` refuses an id that already exists. The user may keep the ids `personal`/`work` or choose others. `root add` creates the folder if its parent exists.
   - **Policies**: explain the defaults first: `personal` allows a public remote; `work` does not; `ai_attribution` is false for both (commits carry no AI co-author line); `git_email` null leaves git config alone. Change with `HAN config set policies.<kind>.<key> <value>` (`public_remote_allowed` and `ai_attribution`: `true`/`false`; `git_email`: a plain email address or `null`). Never relax a work policy without the user stating it explicitly.
   - **Detach a project**: stop Han managing an adopted (or created) project: `HAN detach --name NAME` (name from `HAN list`). It unregisters the project and removes Han's marked blocks from `CLAUDE.md` and `.gitignore` (deleting a file only if Han created it and nothing else is in it); the `han/` folder stays in place, say so. Ask before running it. Starting a new work cycle in a finished project is `/han:idea`, which runs `HAN cycle --name NAME --title SLUG`.
5. Show the resulting settings with `HAN config get`. Suggest `/han:idea` as the next step.
