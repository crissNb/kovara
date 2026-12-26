---
name: using-kovara-knowledge
description: >-
  Deep knowledge discovery, directory browsing, graph traversal, voting, and note ingestion
  through kovara-cli. Use when MCP search_kb/read_kb hits need adjacent or linked context,
  when verifying or rating existing knowledge with upvotes/downvotes, or when capturing
  durable user preferences, cross-repo know-how, or repo-specific learnings into Kovara.
license: MIT
compatibility: Requires kovara-cli and kovara-mcp installed locally.
metadata:
  author: crissNb
  version: "0.1.0"
---

# Using Kovara Knowledge

Kovara stores plain-text Markdown knowledge notes shared across coding agents.
MCP (`search_kb`, `read_kb`) handles quick lookup; `kovara-cli` handles deeper exploration,
feedback voting, and ingestion.

## Quick Decision Flow

1. **Start with MCP** (`search_kb` with current `cwd`, then `read_kb`; use `outline=true` or
   `section=...` on large notes) for fast lookup.
2. **Drop to `kovara-cli`** when you need:
   - neighboring notes in the same or adjacent folders (`adjacent`, `ls`, `tree`)
   - linked concepts, backlinks, or 2-hop graph context (`relations`)
   - rating a note after verifying it in practice (`vote up` / `vote down`)
   - saving new durable knowledge or updating an existing note (`add`, `update`, `link`)

## Core Workflows

### 1. Explore Adjacent & Linked Context

When `read_kb` or `search_kb` surfaces a useful note, inspect its neighborhood before assuming
you have the full picture:

```bash
kovara-cli adjacent <path> --json
kovara-cli relations <path> --depth 2 --json
kovara-cli tree --depth 2
```

Use `kovara-cli search "<query>" --all-projects --json` only when intentionally looking for
patterns from other repositories.

### 2. Vote After Verifying Knowledge

Always vote on notes you actually relied on during a task—never guess before testing:

```bash
# Confirmed accurate and helpful (also refreshes verified_at without altering updated_at)
kovara-cli vote up <path> --by <harness> --reason "Verified against current setup"

# Outdated, wrong, or misleading (always include a concrete --reason)
kovara-cli vote down <path> --by <harness> --reason "Flag --foo was removed in v2"
```

Replace `<harness>` with your runtime (`claude-code`, `codex`, `opencode`, `antigravity`, `cursor`, `copilot`).

### 3. Ingest New Knowledge Organically

Kovara has **no hardcoded directory layout**. Inspect existing folders and check for
near-duplicates before adding a new note:

```bash
kovara-cli tree --depth 2
kovara-cli add <dir/topic-slug.md> --title "Title" --summary "..." --check --json
```

Then either **update** an existing overlapping note (`kovara-cli update` or `link`), or create
a new note (`kovara-cli add` creates parent directories on demand):

```bash
kovara-cli add <dir/topic-slug.md> \
  --title "Short descriptive title" \
  --summary "One-sentence takeaway shown in search results." \
  --scope global \
  --tag tag1 --tag tag2 \
  --rel "related:other/note.md" \
  --content "Durable explanation, why it matters, and [[links]]."
```

Pass `--pinned` on timeless user preferences or hard invariants so they never decay in ranking.

### Scoping Rule (Critical)

- `--scope global` (default): user preferences, coding conventions, and reusable cross-repo
  know-how. Surfaces across every working directory.
- `--scope project`: facts specific to the active repository (architecture, deploy quirks,
  local conventions). `kovara-cli` automatically captures git remote + root commit `origin`
  from `--cwd` so scoping stays stable even if folders move on disk. Pass `--applies-to`
  for multi-repo contracts.

**Never store secrets, tokens, API keys, credentials, or ephemeral one-off debug logs.**

## Detailed References (Load On Demand)

- Full CLI flags and JSON output shapes: [references/cli-reference.md](references/cli-reference.md)
- Note writing quality, directory placement, and relation types: [references/authoring-guide.md](references/authoring-guide.md)
