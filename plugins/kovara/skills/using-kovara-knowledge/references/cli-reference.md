# kovara-cli Reference

Pass `--json` on any command for machine-readable output.

## Discovery & Traversal

```bash
# Scoped search (uses current directory by default; also returns notes linked to the best matches)
kovara-cli search "<query>" [--cwd <dir>] [--all-projects] [--include-superseded] [--dir <prefix>] [--tag <tag>] [--scope global|project] [--limit 10] [--mode auto|fts|hybrid] --json

# Read note (supports exact path or unambiguous stem, plus heading/line slicing)
kovara-cli read <path-or-stem> [--raw | --meta | --outline | --section "<heading>" | --start-line N --max-lines M] --json

# Browse hierarchy
kovara-cli ls [directory] [--recursive] --json
kovara-cli tree [directory] [--depth 2] --json

# Find siblings (same dir), parent-dir notes, and immediate child-dir notes
kovara-cli adjacent <path> --json

# Traverse typed relations and incoming backlinks (1..4 hops)
kovara-cli relations <path> [--depth 2] --json

# Export full or filtered graph
kovara-cli graph [--flatten] [--no-hierarchy] [--no-relations] [--scope global|project] [--dir <prefix>] [--dot | --json]
```

## Ingestion & Editing

```bash
# Dry-run near-duplicate check before writing
kovara-cli add <path> --title "<title>" --summary "<summary>" --check --json

# Add a new note (alias: ingest); reads body from --content, --file <path>, or --file - (stdin)
kovara-cli add <path> \
  --title "<title>" \
  --summary "<one sentence>" \
  --scope global|project \
  [--pinned] \
  [--status active|superseded|retracted|archived] [--valid-from YYYY-MM-DD] [--valid-until YYYY-MM-DD] \
  [--tag <t>]... \
  [--rel "<type>:<target>[:<note>]"]... \
  [--applies-to <repo-slug>]... \
  [--cwd <dir>] [--no-origin] [--overwrite] [--force-new] \
  [--content "<markdown>" | --file <path-or-dash>]

# Update existing note
# (--tag replaces all tags; --valid-from "" and --valid-until "" remove the date)
kovara-cli update <path> [--title ...] [--summary ...] [--scope ...] [--pinned|--no-pinned] [--add-tag <t>]... [--remove-tag <t>]... [--tag <t>]... [--status ...] [--valid-from ...] [--valid-until ...] [--content ... | --append ... | --file ...]

# Move/rename a note AND automatically rewrite incoming/outgoing links + vote history
kovara-cli mv <src> <dst> --json

# Manage typed graph edges
kovara-cli link <src> <target> --type related|depends_on|supersedes|contradicts|part_of [--note "..."]
kovara-cli unlink <src> <target> [--type <type>]

# Delete note and prune empty parent directories
kovara-cli rm <path>
kovara-cli prune --json
```

## Voting, Versioning & Diagnostics

```bash
kovara-cli vote up <path> --by <harness> [--reason "..."]
kovara-cli vote down <path> --by <harness> --reason "<concrete failure or staleness>"
kovara-cli votes [path] [--limit 30] --json

# Optional git-backed vault history & index-aware rollback
kovara-cli git init
kovara-cli git history [path] [--limit 20] [--patch] --json
kovara-cli git restore <rev> [path] --json

kovara-cli info [--cwd <dir>] --json
kovara-cli reindex [--force] --json   # also computes all missing embeddings
```
