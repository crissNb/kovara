---
name: maintaining-kovara
description: >-
  Human-triggered audit and maintenance workflow for the Kovara knowledge base via kovara-cli.
  Verifies link integrity, triages downvoted notes, reconciles contradictions and superseded
  docs, checks directory organization and project scoping, and cleans up vault drift.
disable-model-invocation: true
---

# Maintaining Kovara

Manual maintenance audit invoked explicitly by a human user. Use `kovara-cli` exclusively
(it is a superset of MCP tools) and **confirm destructive edits (deletions, major merges,
or broad re-scoping) with the user before applying them**.

## Maintenance Workflow

Execute these steps in order:

### 1. Baseline Snapshot & Automated Lint

```bash
kovara-cli info --json
kovara-cli reindex --force --json
kovara-cli lint --json
kovara-cli tree --json
```

Summarize counts by severity (`error`, `warning`, `info`) before making changes.

### 2. Triage Downvoted Notes (`NEEDS_REVIEW`)

For every note flagged `NEEDS_REVIEW` (or with recent downvotes in `kovara-cli votes --limit 50 --json`):
1. Read the note (`kovara-cli read <path>`) and all vote reasons (`kovara-cli votes <path>`).
2. Inspect adjacent and linked notes (`kovara-cli adjacent <path>`, `kovara-cli relations <path>`).
3. Propose one of three actions to the user: **revise in place**, **supersede** with a clean note, or **remove**.

### 3. Repair Broken Links & Graph Integrity

- For every `BROKEN_LINK`, check if the target was renamed (`kovara-cli search`) or removed.
- Fix broken frontmatter links (`unlink` / `link`) or rewrite inline `[[wikilinks]]`.
- For `CONTRADICTION` and `SUPERSEDED_ACTIVE` findings, inspect both sides and propose a reconciliation.

### 4. Audit Scoping & Provenance

- Fix `UNBOUND_PROJECT_SCOPE` (either promote to `global` or bind `--applies-to`).
- Resolve `STALE_ORIGIN_PATH` for non-git project notes whose folders moved or were deleted.
- Spot-check `scope: global` vs `scope: project`: verify repo-specific quirks aren't leaking globally and reusable preferences aren't trapped inside one project.

### 5. Taxonomy & Consolidation Pass

Review the directory tree for:
- `DUPLICATE_TITLE` or overlapping notes covering the same topic -> merge or cross-link.
- `ORPHAN_DOC` notes -> link to related notes or relocate using `kovara-cli mv <src> <dst>` (automatically rewrites backlinks).
- `MISSING_SUMMARY` -> add crisp one-sentence summaries to improve `search_kb` quality.
- `EMPTY_DIR` -> remove unused empty directories.

### 6. Final Verification

```bash
kovara-cli reindex --json
kovara-cli lint --json
```

Report what was fixed, what remains pending user input, and final vault health counts.

## Playbooks (Load On Demand)

- Issue-by-issue remediation recipes: [references/lint-playbook.md](references/lint-playbook.md)
- Merging, moving, and taxonomy guidelines: [references/consolidation-checklist.md](references/consolidation-checklist.md)
