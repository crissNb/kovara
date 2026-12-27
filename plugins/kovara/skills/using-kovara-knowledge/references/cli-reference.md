# kovara-cli Reference

Add `--json` for structured output (every command except `prime`, `hook`, `web` and `mcp`).
`<note>` is a path (`databases/sqlite-wal.md`) or just the file name (`sqlite-wal`) if it is unique.
Run `kovara-cli <command> --help` for a description of each option.

## Find and read

```bash
# Uses the current folder to pick project notes; also returns notes linked to the best matches
kovara-cli search "<query>" [--cwd <dir>] [--all-projects] [--include-superseded] [--dir <folder>] [--tag <tag>] [--kind <kind>] [--scope global|project] [--limit 10] [--mode auto|fts|hybrid]

# Whole note, its headings, one section, or some lines. JSON includes content_hash (see below)
kovara-cli read <note> [--raw | --meta | --outline | --section "<heading>" | --start-line N --max-lines M]

kovara-cli ls [folder] [--recursive]
kovara-cli tree [folder] [--depth 2]
kovara-cli adjacent <note>              # notes in the same, parent and child folders
kovara-cli relations <note> [--depth 2] # links, backlinks and links of links (1 to 4 hops)
kovara-cli recent [--since 14d] [--limit 30] # added or changed lately; also takes 2w or a date
kovara-cli graph [--flatten] [--no-hierarchy] [--no-relations] [--scope global|project] [--dir <folder>] [--dot]
```

## Add

```bash
# Before writing: "similar_existing" probably says the same, "neighbours" are the closest notes
kovara-cli add <path> --title "<title>" --summary "<one sentence>" --check --json

# The quoted 'EOF' keeps backticks, $ and quotes in the text as they are
kovara-cli add <path> --title "<title>" --summary "<one sentence>" --scope global --tag <tag> --file - <<'EOF'
Markdown text
EOF

# All options (`ingest` is another name for `add`)
kovara-cli add <path> [--title <t>] [--summary <s>] [--scope global|project] [--pinned] \
  [--status active|superseded|retracted|archived] [--valid-from YYYY-MM-DD] [--valid-until YYYY-MM-DD] \
  [--kind preference|convention|decision|procedure|pitfall|reference] \
  [--tag <t>]... [--alias <other name>]... [--code-ref <file>]... \
  [--rel "<type>:<target>[:<note>]"]... [--applies-to <host/owner/repo>]... \
  [--content "<text>" | --file <file or ->] [--cwd <dir>] [--no-origin] [--by <name>] \
  [--check] [--force-new] [--overwrite] [--allow-secrets]
```

- `--kind` says what the note holds. Preferences, decisions and conventions stay fresh for longer.
- `--alias` is another name that people search for, such as an abbreviation.
- `--code-ref` is a file or folder of the repository that the note describes. Kovara warns whoever
  reads the note once that file changes, until someone updates the note or votes it up there.
- `--by` is only needed if Kovara does not recognize your agent.
- `--allow-secrets` is only for false alarms of the secret check, never for real credentials.

## Change

```bash
# Add a part at the end, or at the end of one section
kovara-cli update <note> [--section "<heading>"] --append - <<'EOF'
Markdown text
EOF

# Correct one place: the old text must match exactly and occur once
kovara-cli update <note> --find "port 3000" --replace "port 4310"

# All options. Text options take '-' for stdin. --section covers the heading and its subsections.
kovara-cli update <note> [--content <text> | --file <file> | --append <text> | --find <old> --replace <new>] \
  [--section "<heading>"] [--expected-hash <content_hash>] \
  [--title <t>] [--summary <s>] [--add-tag <t>]... [--remove-tag <t>]... [--tag <t>]... \
  [--kind <kind>] [--alias <name>]... [--code-ref <file>]... [--by <name>] \
  [--scope global|project] [--applies-to <host/owner/repo>]... [--refresh-origin] [--cwd <dir>] \
  [--pinned | --no-pinned] [--status <status>] [--valid-from <date>] [--valid-until <date>] [--allow-secrets]

kovara-cli mv <note> <new path>   # also rewrites links and vote history
kovara-cli link <note> <target> [--type related|depends_on|supersedes|contradicts|part_of] [--note "<why>"]
kovara-cli unlink <note> <target> [--type <type>]
kovara-cli merge <from> <into> [--content <text>] [--summary <s>] [--dry-run]
kovara-cli supersede <new> <old> [--note "<what changed>"]  # searches return the new note instead
kovara-cli archive <note>... [--undo]                       # no longer found, but not deleted
kovara-cli rm <note> [--dry-run]  # lists the notes that link to it
kovara-cli prune [--dry-run]      # removes empty folders
```

- `merge` adds the text of `<from>` as a section at the end of `<into>`, or replaces both texts with
  `--content` (`-` for stdin). Tags, links, backlinks and votes carry over, and `<from>` is removed.
- A note named `_index.md` describes its folder: its summary is shown with every search result from
  that folder, so it is the place for what holds for all of them.
- `--tag`, `--alias`, `--code-ref` and `--applies-to` replace the whole list. An empty value removes
  it: `--alias ""`, `--kind ""`, `--valid-from ""`.
- `--expected-hash` takes `content_hash` from `read --json` and fails if someone edited the note since.
- `--refresh-origin` records `--cwd` as the note's project, for a project that was moved or renamed.

## Notes for the whole team

A repository can bring notes along in its `.kovara/` folder. Once the user agreed to that, `search`,
`search_kb` and the brief include them, with a full path and marked as `team`.

```bash
kovara-cli --team add <path> --title "<title>" ...   # --team before any command works on that folder
kovara-cli team status
kovara-cli team trust      # only the user can do this, in their own terminal
kovara-cli team untrust
```

Save a note there only if the user wants to share it: it is committed with the code.

## Rate, check and set up

```bash
kovara-cli vote up <note> [--by <name>] [--reason "<how it was verified>"] [--cwd <dir>]
kovara-cli vote down <note> [--by <name>] --reason "<what is wrong>" [--cwd <dir>]
kovara-cli resolve <note> [--by <name>] [--reason "<what was corrected>"] [--cwd <dir>]
kovara-cli votes [note] [--limit 30]

kovara-cli lint [--strict] [--prune-empty-dirs]    # `doctor` is another name for `lint`
kovara-cli doctor [--strict] [--prune-empty-dirs]
kovara-cli consolidate [--plan]                    # what to correct, merge or archive; changes nothing
kovara-cli info [--cwd <dir>]
kovara-cli reindex [--force]                       # also computes missing embeddings

# Optional history of the vault
kovara-cli git init
kovara-cli git status
kovara-cli git diff [note]
kovara-cli git commit [note]... [--message "<text>"]
kovara-cli git history [note] [--limit 20] [--patch]
kovara-cli git restore <revision> [note] [--dry-run]

kovara-cli setup [--harness <name>]... [--status | --verify | --uninstall] [--with-hooks] [--stop-hook] [--copy | --symlink] [--dry-run]
kovara-cli prime [--cwd <dir>] [--max-tokens 500]  # brief for the start of a session
kovara-cli hook <event> [--harness <name>]         # called by the agent's hooks
kovara-cli web [--host 127.0.0.1] [--port 7337] [--open] [--dev]
kovara-cli mcp [--writable] [--transport stdio|streamable-http] [--host <host>] [--port <n>]
```

- A downvote stays open until a later upvote answers it or `resolve` settles all of them. Use
  `resolve` after you corrected the note, or if the downvotes were wrong.
- Two open downvotes on the current text mark the note as "needs review", otherwise it is "disputed".
- Repeating a vote on the same text within a day is not counted. Votes lose weight over time.

## Errors

With `--json`, errors are printed to stderr as `{"error": ..., "code": ..., "candidates": [...]}`.

| Exit | Code | What to do |
| :--- | :--- | :--- |
| 1 | `INVALID`, `IO`, `GIT`, `INDEX`, `BUSY` | Read the message; `BUSY` means another agent is writing, so try again |
| 2 | (usage) | Fix the options |
| 3 | `NOT_FOUND`, `AMBIGUOUS` | Pick a path from `candidates` |
| 4 | `EXISTS`, `CONFLICT` | `EXISTS`: update that note. `CONFLICT`: read it again, then redo the edit |
| 5 | `SECRET_DETECTED`, `MALFORMED_FRONTMATTER` | Remove the credential, or fix the YAML by hand |
