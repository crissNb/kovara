<p>
  <img src="docs/assets/logo.svg" alt="kovara" width="320" />
</p>

**Drop in Kovara to make your agent harness smarter over time.** · [Project page](https://crissnb.github.io/kovara/)

A shared local Markdown knowledge base for Claude Code, Codex, OpenCode, Antigravity, Cursor, and Copilot. Instead of every session starting from scratch—or locking learnings inside one tool—your agents read, link, and vote on the same plain `.md` files in `~/.kovara/kb` (`KOVARA_HOME` overrides). Folders grow organically as notes are added; project-specific notes stay scoped by git repo identity while user preferences and cross-repo know-how follow you everywhere.

![Kovara Notes view](docs/assets/ui-notes.png)

![Kovara Graph view](docs/assets/ui-graph.png)

## Pieces

- `kovara-mcp` — stdio MCP server with two read-only tools: `search_kb` (BM25 with code-identifier matching + 1-hop graph expansion + optional local embeddings) and `read_kb` (full, `outline`, `section`, or line-slice reads with fuzzy stem resolution).
- `kovara-cli` — `search`, `read`, `ls`/`tree`, `adjacent`, `relations`, `graph`, `add`/`mv`, `vote`, `lint`, `prune`, `git`, `prime`, `hook`, `setup`, and `web`.
- `plugins/kovara/` — portable plugin bundle (`using-kovara-knowledge` + manual-only `maintaining-kovara` skills + MCP config).
- Web UI — local tree, Markdown reader/editor with wikilink previews, clustered/hierarchical Canvas graph, `⌘K` search, and audit sheet.

## MCP tools

`kovara-mcp` exposes only two read-only tools. Exact descriptions sent to your agent:

| Tool | Description |
| --- | --- |
| `search_kb` | Search Kovara notes (user preferences, repo conventions, and technical know-how). Returns ranked paths, matching sections, snippets, and review/supersession flags for follow-up via read_kb. Always pass cwd as an absolute workspace path when inside a repo. Not for searching workspace source files; use kovara-cli to browse, vote, or write notes. |
| `read_kb` | Read a Kovara Markdown note by path or filename stem returned by search_kb, a read_kb footer, or kovara-cli. Returns full Markdown by default with warnings and adjacent/relation hints. For large notes, use one mode only (precedence: outline > section > start_line/max_lines). Not for workspace source files. |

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

### Notes at session start

The plugin shows your agent a short brief (pinned notes, notes for the current repository, folder
overview; about 500 tokens) when a session starts and after compaction. Preview it with
`kovara-cli prime`.

- **Claude Code, Codex, Cursor, Copilot:** included in the plugin. Codex asks you to trust the hook
  once in `/hooks`. Cursor's Agents Window currently drops hook context, so the plugin also ships a rule.
- **Antigravity, OpenCode, or no plugin:** run `kovara-cli setup -H <harness> --with-hooks`.
- Add `--stop-hook` to be asked once per session to rate the notes used and save lessons.

Optional local embeddings (`~/.kovara/config.toml`; defaults to SQLite FTS5 BM25):

```toml
[embeddings]
provider = "ollama"       # or "fastembed" (uv tool install '.[embeddings]')
model = "nomic-embed-text"
vector_weight = 0.45      # above 0.5 trusts embeddings more than keywords

[git]
auto_commit = false       # run `kovara-cli git init` for opt-in vault history
```

Run `kovara-cli reindex` after turning embeddings on; later changes are embedded as you search.

### Search

- `getUserName`, `get_user_name` and `user name` find each other. `"exact phrase"` is required, `-word` excludes.
- Weak matches are left out rather than padding the list, so a search can return nothing.
- Notes can expire or be withdrawn: `kovara-cli update <path> --valid-until 2027-03-31` or `--status retracted`.
  Search leaves these out and returns the newest note instead of a superseded one, unless you pass
  `--include-superseded`. `kovara-cli lint` lists notes that depend on outdated ones.
- `python -m evals.retrieval.run` measures search quality on a synthetic vault.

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
