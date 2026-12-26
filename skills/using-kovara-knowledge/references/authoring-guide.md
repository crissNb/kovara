# Authoring & Organization Guide

## What Belongs in Kovara

Store **durable, high-leverage knowledge** that saves future sessions time:
- **User preferences**: commit style, preferred package managers, formatting, review habits (`scope: global`).
- **Cross-repo know-how**: subtle tool gotchas, library patterns, debugging recipes (`scope: global`).
- **Project knowledge**: repo architecture decisions (and *why*), non-obvious invariants, deployment quirks (`scope: project`).

Skip:
- Credentials, API keys, tokens, private personal data.
- Transient task checklists, scratch output, or facts trivially obvious from reading a single file.

## Choosing a Directory Path

Kovara creates directories organically. Before inventing a new folder:
1. Run `kovara-cli tree --depth 2`.
2. Reuse an existing folder when the concept fits alongside existing siblings.
3. Create a new lowercase, hyphenated directory only when introducing a distinct domain (e.g., `preferences/`, `python/`, `databases/sqlite/`, `frontend/react/`).
4. Name files by concept, not date (`sqlite-wal-locking.md`, not `notes-2026-12-26.md`).

## Frontmatter & Body Structure

- **`title`**: Specific and searchable.
- **`summary`**: One sentence capturing the core rule or takeaway (shown in `search_kb` snippets).
- **Body**: Lead with the actionable rule or answer, explain *why* briefly, and include minimal concrete examples.
- **Links**: Use inline `[[path/to/note]]` for natural references and typed `--rel` edges for structural semantics.

## Relation Types

| Type | Use when |
| :--- | :--- |
| `related` | Complementary concept or adjacent topic |
| `depends_on` | This note assumes or builds on the target note |
| `part_of` | Sub-topic belonging to a broader overview note |
| `supersedes` | Replaces an older decision or outdated guide (target flagged by `lint`) |
| `contradicts` | Conflicts with target note and needs human/maintenance reconciliation |

## Scope & Provenance

- `origin` (`repo`, `root_commit`, `path`) is auto-captured from git/cwd for traceability even on `scope: global` notes.
- Only set `--scope project` when the note would be noise or wrong in other repositories.
- For shared contracts spanning multiple repos, pass `--scope project --applies-to github.com/org/api --applies-to github.com/org/web`.
