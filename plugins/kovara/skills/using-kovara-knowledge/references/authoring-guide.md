# Authoring & Organization Guide

## What Belongs in Kovara

Store **durable, high-leverage knowledge** that saves future sessions time:
- **User preferences**: commit style, preferred package managers, formatting, review habits (`scope: global`, `--pinned`).
- **Cross-repo know-how**: subtle tool gotchas, library patterns, debugging recipes (`scope: global`).
- **Project knowledge**: repo architecture decisions (and *why*), non-obvious invariants, deployment quirks (`scope: project`).

Skip:
- Credentials, API keys, tokens, private personal data.
- Transient task checklists, scratch output, or facts trivially obvious from reading a single file.

## Choosing a Directory Path

Kovara creates directories organically. Before inventing a new folder:
1. Run `kovara-cli tree --depth 2`.
2. Run `kovara-cli add <path> --title "..." --summary "..." --check` to catch overlapping notes.
3. Reuse an existing folder when the concept fits alongside existing siblings.
4. Create a new lowercase, hyphenated directory only when introducing a distinct domain (e.g., `preferences/`, `python/`, `databases/sqlite/`, `frontend/react/`).
5. Name files by concept, not date (`sqlite-wal-locking.md`, not `notes-2026-12-26.md`).

## Frontmatter & Body Structure

- **`title`**: Specific and searchable.
- **`summary`**: One sentence capturing the core rule or takeaway (shown in `search_kb` snippets).
- **`pinned`**: Set `--pinned` on enduring preferences/rules so they are exempt from freshness decay.
- **Headings**: Use clean `##` / `###` sections so `search_kb` returns section breadcrumbs and `read_kb(section=...)` can read targeted slices.
- **Links**: Use inline `[[path/to/note]]` for natural references and typed `--rel` edges for structural semantics.

## Relation Types

| Type | Use when |
| :--- | :--- |
| `related` | Complementary concept or adjacent topic |
| `depends_on` | This note assumes or builds on the target note (search also returns the target when this note matches well) |
| `part_of` | Sub-topic belonging to a broader overview note |
| `supersedes` | Replaces an older decision or outdated guide (search returns this note instead of the old one; `read_kb` warns on the old one) |
| `contradicts` | Conflicts with target note and needs human/maintenance reconciliation |

## Scope & Provenance

- `origin` (`repo`, `root_commit`, `path`) is auto-captured from git/cwd for traceability even on `scope: global` notes.
- Only set `--scope project` when the note would be noise or wrong in other repositories.
- When `applies_to` is set on a project note, it is authoritative—pass every matching repo slug (`--applies-to github.com/org/api --applies-to github.com/org/web`).
