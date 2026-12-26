<p>
  <img src="docs/assets/logo.svg" alt="kovara" width="320" />
</p>

Local Markdown knowledge base shared across coding agents (Claude Code, Codex, OpenCode, Antigravity, Cursor, Copilot).

Notes live as plain `.md` files in `~/.kovara/kb` (`KOVARA_HOME` overrides). Folders grow organically as notes are added—nothing is hardcoded. Notes connect through both directory hierarchy and typed graph relations / `[[wikilinks]]`, carry up/down votes, and scope project-specific notes by git repo identity while keeping global preferences and cross-repo know-how visible everywhere.

![Kovara Notes view](docs/assets/ui-notes.png)

![Kovara Graph view](docs/assets/ui-graph.png)

## Pieces

- `kovara-mcp` — stdio MCP server with two read-only tools: `search_kb` (BM25 + 1-hop graph expansion + optional local embeddings) and `read_kb` (full, `outline`, `section`, or line-slice reads with fuzzy stem resolution).
- `kovara-cli` — `search`, `read`, `ls`/`tree`, `adjacent`, `relations`, `graph`, `add`/`mv`, `vote`, `lint`, `prune`, `git`, `setup`, and `web`.
- `plugins/kovara/` — portable plugin bundle (`using-kovara-knowledge` + manual-only `maintaining-kovara` skills + MCP config).
- Web UI — local tree, Markdown reader/editor with wikilink previews, clustered/hierarchical Canvas graph, `⌘K` search, and audit sheet.

## Install

```bash
uv tool install .
```

Wire your harness via its native plugin marketplace or `kovara-cli setup`:

```bash
# Claude Code
/plugin install kovara --marketplace crissNb/kovara

# OpenAI Codex
codex plugin marketplace add https://github.com/crissNb/kovara.git

# OpenCode v2
opencode mcp add kovara --global -- kovara-mcp
kovara-cli setup -H opencode

# Antigravity
agy plugin install https://github.com/crissNb/kovara/tree/main/plugins/kovara

# Cursor / Copilot / all local skills & MCP snippets
npx skills add crissNb/kovara
kovara-cli setup
```

Optional local embeddings (`~/.kovara/config.toml`; defaults to SQLite FTS5 BM25):

```toml
[embeddings]
provider = "ollama"       # or "fastembed" (uv tool install '.[embeddings]')
model = "nomic-embed-text"

[git]
auto_commit = false       # run `kovara-cli git init` for opt-in vault history
```

## Usage

```bash
kovara-cli add databases/sqlite-wal.md --summary "Set busy_timeout before WAL" --content "..."
kovara-cli search "sqlite locking"
kovara-cli adjacent databases/sqlite-wal.md
kovara-cli relations databases/sqlite-wal.md --depth 2
kovara-cli vote up databases/sqlite-wal.md --by claude-code --reason "Verified"
kovara-cli lint
kovara-cli web --open
```

## Development

```bash
uv sync && uv run pytest
cd web && npm install && npm run build
```
