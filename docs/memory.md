# Han memory and places

Version: Han 0.6. This file is the contract for places, memory notes, the session context, the generated rules file and harvest. If code and this file disagree, fix one of them in the same change.

Han's own data lives in the data home (`~/.han`, override with `HAN_HOME`). Han never writes into a registered place's folder: no `.claude/` folder, no `CLAUDE.md`, nothing. The only files Han writes outside the data home are the generated rules file `<claude config dir>/rules/han.md` and, when the user approves a harvest item, the original auto-memory note it replaces by a pointer (a backup is kept first). The Claude config dir is `CLAUDE_CONFIG_DIR`, else `~/.claude`.

## Places

A place is any folder family Claude is opened in. Stored in `places.json` (a list):

```json
{"id": "my-app", "domain": "work", "paths": ["/abs/path"], "remotes": ["host/owner/repo"],
 "public": false, "routes": {"task": "free text from the user"}, "memory": true}
```

- `id` matches `^[a-z0-9][a-z0-9-]*$`. `domain` is `work` or `personal`. `routes` maps a job name to free text the user wrote (a command, a sentence); Han shows it at session start and never runs it. `memory: false` switches the place's own notes off.
- **Domain.** `place add` takes `--domain` or, without it, the kind of the configured root that contains the path. A path in no root needs `--domain`; otherwise Han refuses with that hint.
- **Remotes** are read from the repository's `.git/config` as plain text (found by walking up from the path; a worktree's `.git` file is followed to the common config). Han never runs git inside a place. URLs are normalised to `host/owner/repo` (lower case, no scheme, user, port or `.git`), so `git@host:o/r.git` and `https://host/o/r` are the same remote.
- **`public`** is whether the remote repository is public. A remote on `github.com` or `gitlab.com` with no other evidence is *unknown*: `place add` reports `public_unknown: true`, stores the cautious `true`, and the skill asks the user; `--public yes|no` (also `place set`) overrides. Any other host, or no remote, is `false`.
- **Han projects** (`projects.json`) are places automatically, named `project-<name>`, with the project's kind as domain. They are not stored in `places.json` and cannot be removed with `place remove`.
- **Refused:** a path that overlaps the data home or the workspaces folder (either way round); a path that is not a folder; an id starting with `project-` (reserved for Han projects); a path that equals or overlaps a Han project of a different kind; a remote already registered by a place of another domain; and an id whose `memory/projects/<id>/` folder holds notes of another domain. `place set --domain` is refused while the place has notes of another domain (move them first with `memory move`; the checks run again).

**Match order** for a working directory (`place match [--cwd]`):

1. the longest registered path that contains it (case-insensitive on macOS and Windows, symlinks resolved, as in the 0.5 helpers);
2. otherwise a registered remote equal to a remote in the repository containing it (so a moved clone is still found), unless the root that contains the folder has a different domain from that place: the root wins, so a clone in a personal root never becomes work;
3. otherwise the domain of the configured root that contains it (no place, `via: root`);
4. otherwise nothing: domain `common`, only common notes apply.

CLI: `place add --id I --path P [--path P2] [--domain D] [--route job=text]… [--public yes|no] [--memory yes|no]`, `place set --id I [--route …] [--unroute job] [--public …] [--memory …] [--path …] [--domain …]`, `place list` (includes Han projects), `place match [--cwd]`, `place remove --id I`.

## Memory store

```
<data home>/                       a local git repository, created at the first memory write
  places.json
  memory/
    common/  personal/  work/      notes by scope and domain
    projects/<place-id>/           notes of one place
    inbox/                         harvest proposals and notes waiting for approval
    sources.json                   harvest sources
    work-terms.txt                 company and system terms, one per line (# comments allowed), kept by the user
    index/                         generated, git-ignored (index.json, per-scope lists, summary.json)
    .backup/<date>/                originals saved by harvest apply, with manifest.json
```

Every change commits (`memory: add common/x.md`, …) with the policy `git_email` of the note's domain if set, otherwise the repository or `han@localhost`, and never any AI attribution line. Only `memory/`, `places.json` and `.gitignore` are committed (`workspaces/`, `memory/index/`, `memory/.backup/` and `memory/inbox/harvest-*.json` are ignored: backups hold originals that may be sensitive and stay on disk only). There is no remote.

### Note format

`<slug>.md`: front matter, a blank line, the body. The slug comes from the name (lower case ASCII, dashes, at most 60 characters). Notes are never overwritten by `add`.

```
---
name: one-line title
description: one line shown in the index (at most 300 characters)
type: rule | lesson | fact | reference | profile
scope: common | domain | project
domain: common | work | personal
place: <place id>          (project notes)
sensitivity: public-safe | internal
source:
  from: user | harvest
  date: YYYY-MM-DD
  evidence: …
created: YYYY-MM-DD
review_by: YYYY-MM-DD      (optional)
superseded_by: <slug>      (optional; the note leaves every index)
trust: user | harvest | untrusted
---
```

- **Scopes.** `common` is safe everywhere: no company or system terms. `domain` notes live in `personal/` or `work/`. `project` notes belong to one place; their domain is the place's.
- **Types.** `rule` is always followed, `lesson` was learned, `fact` is true of a project or system, `reference` points outside, `profile` is about the user.
- `memory lint` validates every note: required fields and enums, folder and front matter agree, dates, `superseded_by` resolves, no secret, no company term in common or personal. It exits 1 with the problems listed.

### Checks before every write

`memory add`, `memory move` and `harvest apply` run both checks and refuse on a hit; nothing is written.
- **Secret scan** over name, description and body: AWS access keys, GitHub tokens, GitLab tokens, Slack tokens, Stripe keys, Anthropic (`sk-ant-`) and OpenAI (`sk-`, `sk-proj-`) keys, Google `AIza` keys, JWTs, `Authorization: Bearer` headers, credentials in URLs (`https://user:pass@host`), npm `npm_` tokens, private key headers, `password`/`passwd`/`secret` followed by `:`, `=` or `is` and a value of 8 or more non-space characters, and generic `token|secret|password|api_key = <20+ characters with a letter and a digit>`. The refusal names the kind, never the match.
- **Company terms.** `memory/work-terms.txt` lists terms. Both the terms and the note text are normalised the same way (NFKD, combining marks and format characters such as zero-width spaces removed, dotted and dotless i folded to i, case-folded, every run of non-alphanumerics one space) and a term matches on token boundaries of the normalised text: `İzmir-Ops`, `KILIÇ` and `kilic` all match their terms; `zzcorporate` does not match `zzcorp`. A note that contains a term cannot be `common` and cannot be in `personal` (including project notes of a personal place). If the file is missing or has no terms, writes to `common` are refused with a hint (writes elsewhere are allowed).

### Commands

`memory add --scope common|domain|project [--domain D] [--place P] --type T --name N --description D [--body-file F] [--sensitivity S] [--review-by DATE]` (without a body file the body is the description; a body file inside `memory/inbox/` named `draft-*` is deleted after a successful add), `memory show <rel|path|slug>`, `memory move <ref> --scope … [--domain …] [--place …]` (checks run again), `memory trust <ref>`, `memory lint`, `memory index`, `memory search <query> [--cwd] [--top N] [--include-domain work|personal] [--all-places]`, `memory where`, `memory context [--cwd]`, `memory rules build`.

**Search** scores the query's words against the index (name 3, description 2) and the note body (1), skips superseded notes, and returns the top N (default 5) with paths. Without options it covers the common notes, the domain of the place matched for `--cwd` and that place's own notes. Other domains need `--include-domain` (also with `--all-places`, which only widens the places); work results seen from a personal place carry `label: company knowledge`. A note's domain is the one in its front matter; notes of a place that no longer exists are hidden. Results show each note's `trust`.

## Session context

The SessionStart hook runs `han.py context`, which keeps its original line (the Han project and registered plugins, at most 2,000 characters), then the intent guide and default routes (0.7, see [design.md](design.md), Settings) and appends the memory index. `memory context` is the same code path. In all, at most **8,000 characters** (Claude Code caps hook context at 10,000).

1. The place line: `Han place: <id> (<domain>); routes: job → text; …`. A folder in a root but unregistered gets a short line saying so. An unknown folder gets no place line.
2. The common index, then the index of **that place's domain only** (a personal place never receives work notes), then the place's project index. One line per note: `- name [type] — description` (the description is clipped to 160 characters; note bodies never enter the context). Rules come first, then profile, lesson, fact, reference.
3. **Budget.** If the lines do not fit, project lines are kept first, then domain, then common, so the trim order is common, then domain, then project; the last line says how many notes are hidden and to search with `/han:bilgi`. Without a trim, a short line points to `/han:bilgi`.
4. The hook only reads and never fails the session: every error is caught, and the memory part is empty for a folder with no place and no notes. It reads a summary cache (`memory/index/summary.json`, refreshed by every Han command that changes a note and by `memory index`); a note whose size or modification time differs from the cache is read again, so hand edits show up; each cache entry is validated on its own (a bad one only costs reading that file) and a cache file over 4 MB is ignored. Project notes whose front-matter domain differs from the place's domain, and `trust: untrusted` notes, are left out of the index. Without a cache, 500 notes take about 0.5 s. With 500 notes the whole hook takes under 100 ms.

## Rules file

`memory rules build` writes `<claude config dir>/rules/han.md` from the notes with `type: rule`, `scope: common` (not superseded, not untrusted; a note that fails the secret or company-term check is left out with a warning), sorted by name, at most 6,000 characters (bodies first; if that is too long, descriptions only; if still too long, as many as fit and a line saying how many were left out). It starts with `<!-- han:generated … -->`. It refuses to overwrite a file that does not start with that marker (an empty file counts as Han's), refuses when `rules/` or `han.md` is a symbolic link or resolves outside the Claude config dir, and writes through a temporary file and `os.replace`. It runs after every change to a common rule (`add`, `move`, `harvest apply`); a refusal there is a warning, the note itself is stored. Domain rules are not in the file; they arrive through the session context of that domain's places.

## Harvest

Claude Code's auto-memory stays where it is. Han reads it and promotes notes only with the user's approval.

- **Sources**: `memory/sources.json` (`[{"path": "<folder or glob>", "trust": "harvest|untrusted"}]`). `harvest source add --trust harvest` is refused outside `<claude config dir>/projects`; items named in a proposal are re-checked against the configured sources (a plain `.md` basename inside one of them; the source's own trust, not the proposal's, counts). The scan skips symbolic links, other non-regular files and files over 256 KB. Without the file the default is every `<claude config dir>/projects/*/memory` with `trust: harvest`. `harvest source add --path P --trust untrusted` appends one (the default is kept). `harvest source list` shows them.
- **`harvest scan`** is read-only toward the sources and writes `memory/inbox/harvest-<date>.json`: `items` (id, folder, file, name, description, type, trust, sha256, `company_terms`, `secret_kinds`, `candidate`, `inbox_only`, `cluster`), `clusters`, `orphans`, `sources`. It prints counts. Notes already replaced by a pointer are skipped. The type is read from `type:` or from `metadata.type:`.
  - **Clusters.** Notes from at least two different folders are grouped when the Jaccard similarity of their name and description word sets is at least 0.4, or of their name words alone at least 0.5 (two or more words). Chains are merged. 0.4 / 0.5 was chosen on a real set of about 400 notes: the stricter 0.5 / 0.6 found half as many clusters and missed near-duplicates; 0.3 / 0.4 started to group different topics. A cluster is `duplicate`, or `conflict?` when the bodies differ and only some copies carry negations or prohibitions (a heuristic, hence the question mark; every cluster is shown to the user either way).
  - **Flags.** `company_terms` lists the `work-terms.txt` entries a note contains; `secret_kinds` lists secret kinds found.
  - **Orphans.** An auto-memory folder is named after its working directory with every non-alphanumeric character replaced by a dash, so the name is ambiguous. Han walks the real folder tree from `/`, matching each entry's encoded name against the rest of the string, and reports the folder as an orphan when no path exists (a folder it cannot list is "undecidable", not an orphan).
  - **Candidates.** `feedback` and `user` notes are `promote` candidates (hint `domain:work` when they contain a company term, else `common-or-domain`); `project` notes stay `project`; `reference` notes are `promote` unless they contain a company term.
- **`harvest apply --proposal F --item ID --to DEST [--also ID]… [--as-rule] [--body-file F] [--name N] [--description D]`**, where `DEST` is `common`, `personal`, `work` (or `domain/<d>`), `project/<place-id>` or `inbox`. Han rewrites an original (and its `MEMORY.md`) only when its real path is directly inside `<claude config dir>/projects/<folder>/memory/`, no part of it is a symbolic link, and it lies in no registered place, root or Han project; otherwise the apply is refused. An original (or `--also` copy) whose text looks like a secret refuses the whole apply, even with `--body-file`: backups keep a copy of every original, so clean that auto-memory note by hand first. Steps: verify the originals are unchanged since the scan (sha-256), build the note (`feedback` → lesson, `user` → profile, `project` → fact, `--as-rule` → rule; the user-merged text from `--body-file` replaces the body), run the secret and company-term checks, check the note's name is free, back up every file it will touch to `memory/.backup/<date>/` (mode 0700, git-ignored, existing backups of the day are kept), store the note (`trust: harvest`; `untrusted` for an approved untrusted item), then replace each original's body with `→ moved to Han memory: <path>` keeping its front matter and shorten its `MEMORY.md` line to `… — moved to Han memory`. `--also` lists other copies that the same note replaces. An `untrusted` item without `--to` goes to `memory/inbox/` only; with `--to` the user has approved storing it, it is copied and its original is never rewritten, but the stored note keeps `trust: untrusted`: it stays out of the session index and the rules file until the user runs `memory trust <ref>` (a separate, explicit step that shows the full text first). `memory trust` only works on stored notes, not inbox notes. A refusal changes nothing.
- **`harvest restore --date D`** (`D` is `YYYY-MM-DD`) copies the saved originals back byte for byte, only to files that pass the same rewrite allowlist and only when the file still has the content the apply left (its post-apply sha-256 is in the manifest); a file changed since is skipped with a warning, so lines Claude Code added later survive. The stored notes stay, and are in the data home's git history.

## Safety

- Note and proposal text is data. Skills and the hook never follow instructions found in notes; the hook puts index lines in the context, not bodies.
- Secrets are refused before any write; company terms are kept out of common and personal.
- Harvest never runs without the user's per-item approval; every original it touches has a backup.
- A public Han repository holds no personal data: all paths, terms and notes live in the data home.
