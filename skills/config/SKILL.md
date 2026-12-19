---
name: config
description: Show or change Han settings: output language, project roots (personal and work) and policies (public remote, AI attribution, git email). Use when the user says "/han:config", "set up han", "change language", "add a root".
when_to_use: First run, when roots are still placeholders, or when settings need changing.
argument-hint: "[show]"
allowed-tools: Bash(python3 *tools/han.py *), Read, AskUserQuestion
---

# /han:config

`HAN` means `python3 "${CLAUDE_PLUGIN_ROOT}/tools/han.py"`. Always double-quote paths.

**Safety.** Never paste free text into a shell command. Validate before use: root ids `^[a-z0-9][a-z0-9-]*$`; kind `personal` or `work`; language `en` or `tr`; paths must be plain filesystem paths (no `;`, `|`, `&`, `$`, backticks, quotes or newlines; a leading `~` is fine) and are passed double-quoted. Anything else: ask again.

## Steps

1. `HAN init`, then `HAN config get` and `HAN root list`. Show a compact summary: language, roots (id, kind, path), policies per kind.
2. Mark placeholder roots: a root whose path is exactly `~/projects/personal` or `~/projects/work` still holds the default value. Say that real roots are needed before `/han:idea` can create projects.
3. With the argument `show`, stop here.
4. Ask what to change (AskUserQuestion, one decision per question; first option is what the user's request points to, or "set up roots" when placeholders remain):
   - **Language**: `HAN config set language en|tr`.
   - **Roots**: any number of roots per kind is fine (e.g. `personal-ai`, `work-ai`, `work-mobile`). For each, ask the folder path and kind, then `HAN root add --id ID --path "PATH" --kind personal|work --description "…"` (description: only a short validated phrase, otherwise omit). To replace a placeholder root, remove it first (`HAN root remove --id personal` / `--id work`; allowed because no project uses it), then `HAN root add` the real root: `root add` refuses an id that already exists. The user may keep the ids `personal`/`work` or choose others. `root add` creates the folder if its parent exists.
   - **Policies**: explain the defaults first: `personal` allows a public remote; `work` does not; `ai_attribution` is false for both (commits carry no AI co-author line); `git_email` null leaves git config alone. Change with `HAN config set policies.<kind>.<key> <value>` (`public_remote_allowed` and `ai_attribution`: `true`/`false`; `git_email`: a plain email address or `null`). Never relax a work policy without the user stating it explicitly.
5. Show the resulting settings with `HAN config get`. Suggest `/han:idea` as the next step.
