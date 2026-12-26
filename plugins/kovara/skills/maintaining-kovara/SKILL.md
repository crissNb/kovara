---
name: maintaining-kovara
description: >-
  Human-triggered audit and maintenance workflow for the Kovara knowledge base via kovara-cli.
  Verifies link integrity, triages downvoted or disputed notes, reconciles contradictions
  and superseded docs, checks staleness, duplicates, directory organization, and scoping.
disable-model-invocation: true
license: MIT
compatibility: Requires kovara-cli installed locally.
metadata:
  author: crissNb
  version: "0.1.0"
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

### 2. Triage Downvoted & Disputed Notes (`NEEDS_REVIEW`, `DISPUTED`)

For every note flagged `NEEDS_REVIEW` or `DISPUTED` (and recent downvotes in `kovara-cli votes --limit 50 --json`):
1. Read the note (`kovara-cli read <path>`) and all vote reasons (`kovara-cli votes <path>`).
2. Inspect adjacent and linked notes (`kovara-cli adjacent <path>`, `kovara-cli relations <path>`).
3. Propose one of three actions to the user: **revise in place**, **supersede** with a clean note, or **remove**.

### 3. Repair Broken Links, Ambiguous Links & Conflicts

- For `BROKEN_LINK`, search for a renamed target (`kovara-cli search`), then `unlink` + `link` or rewrite inline `[[wikilinks]]`.
- For `AMBIGUOUS_LINK`, qualify short `[[stem]]` links with their full vault-relative path.
- For `CONTRADICTION` and `SUPERSEDED_ACTIVE`, inspect both sides and propose a reconciliation.

### 4. Audit Scoping, Staleness & Provenance

- Fix `UNBOUND_PROJECT_SCOPE` (promote to `global` or bind `--applies-to`).
- Resolve `STALE_ORIGIN_PATH` for moved non-git folders.
- Review `STALE_UNVERIFIED` notes: verify and `vote up` (refreshes `verified_at`), update content, mark `--pinned` if timeless, or propose removal.

### 5. Taxonomy, Duplicates & Cleanup Pass

Review the directory tree for:
- `DUPLICATE_TITLE` and `SIMILAR_DOCS` -> merge overlapping notes or clarify distinct titles.
- `ORPHAN_DOC` -> link to related notes or relocate using `kovara-cli mv <src> <dst>` (rewrites incoming/outgoing links and vote history).
- `MISSING_SUMMARY` -> add crisp one-sentence summaries.
- `EMPTY_DIR` -> run `kovara-cli prune`.

### 6. Final Verification

```bash
kovara-cli reindex --json
kovara-cli lint --json
```

Report what was fixed, what remains pending user input, and final vault health counts.

## Playbooks (Load On Demand)

- Issue-by-issue remediation recipes: [references/lint-playbook.md](references/lint-playbook.md)
- Merging, moving, and taxonomy guidelines: [references/consolidation-checklist.md](references/consolidation-checklist.md)
