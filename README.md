<p>
  <img src="docs/assets/logo.svg" alt="kovara" width="320" />
</p>

**Drop in Kovara to make your agent harness smarter over time.** · [Project page](https://crissnb.github.io/kovara/)

A shared local Markdown knowledge base for Claude Code, Codex, OpenCode, Antigravity, Cursor, and Copilot. Instead of every session starting from scratch—or locking learnings inside one tool—your agents read, link, and vote on the same plain `.md` files in `~/.kovara/kb` (`KOVARA_HOME` overrides). Folders grow organically as notes are added; project-specific notes stay scoped by git repo identity while user preferences and cross-repo know-how follow you everywhere.

![Kovara Notes view](docs/assets/ui-notes.png)

![Kovara Graph view](docs/assets/ui-graph.png)

## Pieces

- `kovara-mcp` — MCP server (stdio or HTTP) with two read-only tools: `search_kb` (BM25 with code-identifier matching + link-aware ranking + optional local embeddings) and `read_kb` (whole notes, outlines, sections or line ranges, by path or file name).
- `kovara-cli` — `search`, `read`, `ls`/`tree`, `adjacent`, `relations`, `graph`, `recent`, `add`/`update`/`mv`/`merge`/`supersede`/`archive`/`rm`, `vote`, `consolidate`, `lint`, `team`, `prune`, `git`, `prime`, `hook`, `setup`, and `web`.
- `plugins/kovara/` — portable plugin bundle (`using-kovara-knowledge` + manual-only `maintaining-kovara` skills + MCP config).
- Web UI — local tree, Markdown reader/editor with wikilink previews, version history, clustered/hierarchical Canvas graph, `⌘K` search, and a review queue.

## MCP tools

By default `kovara-mcp` exposes only two read-only tools. Exact descriptions sent to your agent:

| Tool | Description |
| --- | --- |
| `search_kb` | Search Kovara notes (user preferences, repo conventions, and technical know-how). Returns ranked paths with the best matching section, a snippet, and warnings such as stale, needs-review or contradicts; open them with read_kb. Pass cwd (absolute workspace path) when working in a repo, or its project notes may be missing. Not for searching workspace source files. |
| `read_kb` | Read a Kovara note by the path (or unambiguous filename stem) that search_kb, a read_kb footer, or kovara-cli returned. Shows warnings, the text, and related notes. Long notes are cut after an outline and a preview: continue with section or start_line, or pass full. If several modes are given, the first of outline, section, start_line/max_lines, full wins. Not for workspace source files. |

Project notes are matched to the workspace from the `cwd` argument, the `KOVARA_CWD` environment variable, or `CLAUDE_PROJECT_DIR` (set by Claude Code); each search result says which workspace was used. For Cursor and VS Code, set `"env": {"KOVARA_CWD": "${workspaceFolder}"}` in the project's MCP config.

### Agents that cannot run `kovara-cli`

`kovara-mcp --writable` (or `KOVARA_MCP_WRITABLE=1`) adds two tools, for Claude Desktop, remote agents and
sandboxes that cannot reach `~/.kovara`. Moving and deleting notes stays with `kovara-cli`.

| Tool | Description |
| --- | --- |
| `upsert_kb` | Save a lesson, decision or preference as a Kovara note, or change a note. Search first and extend the note that covers the topic instead of adding a second one. Save only what the next session could not find out quickly itself, never credentials. mode=create needs summary and content, and never overwrites. Metadata that you leave out stays as it is. |
| `vote_kb` | Rate a Kovara note after checking it in your work: up if it was right, down if it was wrong or outdated. resolve settles earlier downvotes once you corrected the note. Changes no text. |

`kovara-cli setup -H claude-desktop` prints the config for Claude Desktop.

### The graph inside the conversation

`kovara-mcp --app` (or `KOVARA_MCP_APP=1`) adds a tool that shows the map of notes as an
[MCP App](https://modelcontextprotocol.io/extensions/apps/overview), for example in Claude Desktop, claude.ai,
VS Code and Cursor. Click a note to see its links, double-click to read it. The page loads nothing from the
network. Clients without MCP Apps, such as Claude Code, get a short text summary instead.

| Tool | Description |
| --- | --- |
| `explore_kb` | Show the user a map of their Kovara notes and how they link to each other. Only for when the user wants to see or browse them; to look something up, use search_kb. |

### Resources and prompts

They cost no tool descriptions. In Claude Code, type `@` for the resources and `/` for the prompts.

- Resources: `kovara://index/pinned`, `kovara://index/tree` and `kovara://note/{path}`.
- Prompts: `brief` (notes for this repository), `capture` (save what we learned) and `audit` (check the notes).

### One server for several agents

```bash
kovara-mcp --transport streamable-http          # http://127.0.0.1:7338/mcp
claude mcp add -s user --transport http kovara http://127.0.0.1:7338/mcp \
  --header "Authorization: Bearer $(cat ~/.kovara/mcp_token)"
```

The agents then share one process and one loaded embedding model. `kovara-cli web` serves the same endpoint
at its own address. Every request needs the token from `~/.kovara/mcp_token`, or your own in
`KOVARA_MCP_TOKEN`. A shared server cannot see which repository an agent works in, so agents must pass `cwd`.

## Install

```bash
uv tool install .
```

Then install the plugin for your harness. It contains the skills, the session hook and the MCP server:

```bash
# Claude Code
claude plugin marketplace add crissNb/kovara
claude plugin install kovara@kovara

# OpenAI Codex
codex plugin marketplace add https://github.com/crissNb/kovara.git
codex plugin add kovara@kovara

# Antigravity
agy plugin install https://github.com/crissNb/kovara

# Copilot CLI
copilot plugin marketplace add crissNb/kovara
copilot plugin install kovara@kovara
```

For OpenCode, Cursor, or a setup without plugins:

```bash
kovara-cli setup                 # installs the skills and prints the MCP config for each harness
opencode mcp add kovara --global -- kovara-mcp
kovara-cli setup --status        # what is installed, and whether it is up to date
kovara-cli setup --uninstall     # removes the skills and hooks again
```

Setup needs two copies of the skills at most: `~/.claude/skills` for Claude Code and `~/.agents/skills`, which the other harnesses share.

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

[reranker]
provider = "fastembed"    # a small local model reads the 20 best matches again; off by default
model = "Xenova/ms-marco-MiniLM-L-6-v2"   # English, 80 MB; or BAAI/bge-reranker-v2-m3-int8

[git]
auto_commit = false       # run `kovara-cli git init` for opt-in vault history

[usage]
track = true              # count per day how often a note is found and opened
```

Usage counts stay in `~/.kovara/index.sqlite`. `kovara-cli lint` uses them to report notes that
searches keep finding but nobody opens.

Run `kovara-cli reindex` after turning embeddings on; later changes are embedded as you search.

### Search

- `getUserName`, `get_user_name` and `user name` find each other. `"exact phrase"` is required, `-word` excludes.
- Weak matches are left out rather than padding the list, so a search can return nothing.
- Notes can expire or be withdrawn: `kovara-cli update <path> --valid-until 2027-03-31` or `--status retracted`.
  Search leaves these out and returns the newest note instead of a superseded one, unless you pass
  `--include-superseded`. `kovara-cli lint` lists notes that depend on outdated ones.
- `python -m evals.retrieval.run` measures search quality on a synthetic vault.
- `python -m evals.scale` measures searching, reading and updating with 2,000 notes.
- `python -m evals.skills.run` lets Claude Code use the skills in throwaway vaults and checks the result.
  With `--compare` it repeats every task without the skills, to show what they change.
- `python -m evals.skills.triggers` checks whether Claude Code turns to Kovara for the right requests.
  It uses your Claude plan or API credits.

### Which notes to trust

- `--kind preference|convention|decision|procedure|pitfall|reference` says what a note holds.
  Preferences, decisions and conventions stay fresh for longer than steps and facts.
- `--code-ref src/auth.py` names a file the note describes. Kovara warns readers once that file
  changes, until someone updates the note or votes it up.
- A downvote stays visible until a later upvote answers it, or `kovara-cli resolve <note>` settles it
  after a correction. Votes lose weight over time.

### Notes for the whole team

A repository can bring notes along in its `.kovara/` folder, as Markdown files that are reviewed and
committed like code. `kovara-cli --team <command>` works on that folder, e.g. `--team add` or
`--team lint`.

Anyone who can commit there could use such notes to influence your agents. So Kovara ignores them
until you run `kovara-cli team trust` in the repository, which needs a terminal and is refused to
agents. After that, searches and the brief include them, marked as notes that you did not write.
`kovara-cli team untrust` ends it.

### Keeping the vault tidy

- `kovara-cli consolidate` lists what to correct, merge, date or archive, most important first, each
  with the command for it. It changes nothing: you or your agent decide. In Claude Code,
  `/kovara:maintaining-kovara` goes through it with you.
- `kovara-cli merge <from> <into>` carries over tags, links and votes and corrects links to the old
  note. `kovara-cli supersede <new> <old>` keeps the old note for its history but out of the results.
- `kovara-cli recent --since 7d` shows what agents have written lately.
- The summary of a note named `_index.md` is shown with every search result from its folder.

### Web UI

`kovara-cli web --open` shows the vault in the browser. It only listens on your computer, loads nothing
from other servers (pictures in notes become links), and follows along while agents write.

- A note opens with the reasons to doubt it, such as open downvotes or a newer note that replaces it.
  **RESOLVE** settles the downvotes once you have checked the note.
- If an agent saves a note while you edit it, your text stays and you choose which version to keep.
- **HISTORY** shows earlier versions, what restoring one would change, and restores it. This needs
  `kovara-cli git init`.
- **HEALTH** lists the findings of `kovara-cli lint`. **QUICK FIXES** are those you can settle with one
  click.
- **GRAPH** draws links to missing notes as dashed circles.

## Usage

```bash
kovara-cli add databases/sqlite-wal.md --summary "Set busy_timeout before WAL" --content "..."
kovara-cli search "sqlite locking"
kovara-cli adjacent databases/sqlite-wal.md
kovara-cli relations databases/sqlite-wal.md --depth 2
kovara-cli vote up databases/sqlite-wal.md --by claude-code --reason "Verified"
kovara-cli update sqlite-wal --section "Pitfalls" --append - < pitfall.md
kovara-cli update sqlite-wal --find "timeout=1000" --replace "timeout=5000"
kovara-cli mv sqlite-wal databases/sqlite/wal.md   # links and votes follow
kovara-cli lint
kovara-cli web --open
```

`update --expected-hash <content_hash>` refuses to overwrite an edit someone made since you read the
note. With `--json`, errors are JSON on stderr, and each kind has its own exit code. See the
[CLI reference](plugins/kovara/skills/using-kovara-knowledge/references/cli-reference.md).

## Development

```bash
uv sync && uv run pytest
cd web && npm install && npm test && npm run build   # tests need Node 22.18 or newer
```
