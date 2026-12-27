# Authoring & Organization Guide

## What belongs in Kovara

| Save | Skip |
| :--- | :--- |
| "We deploy with `make`, but a retry within 90 seconds always fails" | "Deploy with `make deploy`" (it is in the Makefile) |
| "Chose SQLite over Postgres because it must run offline" | "The project uses SQLite" (it is in the code) |
| "The user wants named exports in every project" | "Renamed two exports today" (progress report) |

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
- **`kind`** (optional):

  | Kind | For |
  | :--- | :--- |
  | `preference` | What the user wants |
  | `convention` | A rule the team or project follows |
  | `decision` | What was chosen, and why |
  | `procedure` | Steps that work |
  | `pitfall` | A failure, its cause and what to do instead |
  | `reference` | Facts to look up |

- **`aliases`** (optional): Other names people search for, such as `JWT rotation` for "Token refresh".
- **`code_refs`** (optional): Files the note describes, if it becomes wrong when they change.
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

- `origin` (`repo`, `root_commit`, `path`, `head_commit`) is auto-captured from git/cwd for traceability even on `scope: global` notes.
- `author` and `verified_by` are filled in for the agent that runs the command.
- Only set `--scope project` when the note would be noise or wrong in other repositories.
- When `applies_to` is set on a project note, it is authoritative—pass every matching repo slug (`--applies-to github.com/org/api --applies-to github.com/org/web`).
