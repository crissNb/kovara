# kovara

A local Markdown knowledge base shared across coding agents (Claude Code, Codex, OpenCode, Antigravity, etc.).

Notes live as plain `.md` files in `~/.kovara/kb` (override with `KOVARA_HOME`). Folders are created organically as notes are added—nothing is hardcoded. Notes connect both through their directory hierarchy and via typed graph relations / `[[wikilinks]]`, carry up/down votes, and filter project-specific notes by git repo identity while keeping global preferences and cross-repo know-how visible everywhere.

## Pieces

- `kovara-mcp` — stdio MCP server exposing two read-only tools: `search_kb` and `read_kb`.
- `kovara-cli` — deeper search, `ls`/`tree`, `adjacent` siblings, `relations`, `vote`, `add`/`mv`, `lint`, and `web`.
- `skills/` — `using-kovara-knowledge` (agent usage) and `maintaining-kovara` (manual human audit).
- Web UI — local viewer/editor with directory tree, flattened or hierarchical graph view, search, and health checks.

## Install

```bash
uv tool install .
kovara-cli setup          # installs skills and prints MCP config for each harness
```

For local hybrid embeddings (optional; defaults to SQLite FTS5 BM25):

```toml
# ~/.kovara/config.toml
[embeddings]
provider = "ollama"       # or "fastembed" (install with: uv tool install '.[embeddings]')
model = "nomic-embed-text"
```

## Common commands

```bash
kovara-cli add python/sqlite-wal.md --summary "Pair WAL with busy_timeout" --content "..."
kovara-cli search "sqlite locking"
kovara-cli adjacent python/sqlite-wal.md
kovara-cli relations python/sqlite-wal.md --depth 2
kovara-cli vote up python/sqlite-wal.md --by claude-code --reason "Verified"
kovara-cli lint
kovara-cli web --open
```

## Development

```bash
uv sync
uv run pytest
cd web && npm install && npm run build
```
