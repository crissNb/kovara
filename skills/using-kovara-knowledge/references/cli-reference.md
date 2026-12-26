# kovara-cli Reference

Pass `--json` on any command for machine-readable output.

## Discovery & Traversal

```bash
# Scoped search (uses current directory by default)
kovara-cli search "<query>" [--cwd <dir>] [--all-projects] [--dir <prefix>] [--tag <tag>] [--scope global|project] [--limit 10] [--mode auto|fts|hybrid] --json

# Read note (raw markdown or structured JSON with adjacent + relations)
kovara-cli read <path> [--raw | --meta] --json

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
# Add a new note (alias: ingest); reads body from --content, --file, or stdin
kovara-cli add <path> \
  --title "<title>" \
  --summary "<one sentence>" \
  --scope global|project \
  [--tag <t>]... \
  [--rel "<type>:<target>[:<note>]"]... \
  [--applies-to <repo-slug>]... \
  [--cwd <dir>] [--no-origin] [--overwrite] \
  [--content "<markdown>" | --file <path-or-dash>]

# Update existing note
kovara-cli update <path> [--title ...] [--summary ...] [--scope ...] [--tag ...] [--content ... | --append ... | --file ...]

# Move/rename a note AND automatically rewrite all incoming links across the vault
kovara-cli mv <src> <dst> --json

# Manage typed graph edges
kovara-cli link <src> <target> --type related|depends_on|supersedes|contradicts|part_of [--note "..."]
kovara-cli unlink <src> <target> [--type <type>]

# Delete note and prune empty parent directories
kovara-cli rm <path>
```

## Voting & Diagnostics

```bash
kovara-cli vote up <path> --by <harness> [--reason "..."]
kovara-cli vote down <path> --by <harness> --reason "<concrete failure or staleness>"
kovara-cli votes [path] [--limit 30] --json

kovara-cli info [--cwd <dir>] --json
kovara-cli reindex [--force] --json
```
