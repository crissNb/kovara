# Lint Issue Remediation Playbook

| Lint Code | Severity | Verification & Fix |
| :--- | :--- | :--- |
| `BROKEN_LINK` | error | Search vault for renamed target (`kovara-cli search`). Either `unlink` + `link` to the real path, create the missing note if warranted, or remove the dead link. |
| `UNBOUND_PROJECT_SCOPE` | error | Inspect note body. If reusable everywhere, `kovara-cli update <path> --scope global`. If repo-specific, `kovara-cli update <path> --applies-to <host/owner/repo>`. |
| `NEEDS_REVIEW` | warning | Run `kovara-cli votes <path>` and read every downvote `--reason`. Verify against current codebase/docs, then revise (`update`), supersede (`add` + `link --type supersedes`), or ask user before `rm`. |
| `AMBIGUOUS_LINK` | warning | Multiple notes share the same stem; rewrite `[[stem]]` to the explicit vault-relative `[[dir/stem]]` path. |
| `CONTRADICTION` | warning | Read both notes (`read`). Identify which fact is current, update or remove the stale claim, then `unlink` the `contradicts` edge (or convert to `supersedes`). |
| `STALE_ORIGIN_PATH` | warning | Check whether the directory moved to a git repo (bind `--applies-to <repo>`) or is obsolete (promote to `global` or ask user to archive/remove). |
| `DUPLICATE_TITLE` | warning | Compare both notes (`read`). Merge if redundant, or rename titles so each note's distinction is obvious in `search_kb`. |
| `DISPUTED` | info | Single unrefuted downvote; inspect `kovara-cli votes <path>`, verify the claim, and either `vote up` to confirm or `update` to fix. |
| `STALE_UNVERIFIED` | info | Note unverified past `freshness.stale_days`; confirm still valid (`vote up`), revise (`update`), mark timeless (`update --pinned`), or ask user to remove. |
| `SIMILAR_DOCS` | info | High topic overlap between two differently titled notes; compare both and merge, clarify boundaries, or cross-link. |
| `STALE_DEPENDENCY` | warning | Read the note and the dependency named in the message. If the note still holds, point `depends_on` at the current note; otherwise revise it. |
| `SUPERSESSION_CYCLE` | error | Notes supersede each other in a circle, so search cannot tell which is newest. `unlink` the `supersedes` edge that points from the older to the newer note. |
| `SUPERSEDED_ACTIVE` | info | Check incoming backlinks (`kovara-cli relations <old>`) to see if anything still references the superseded note; redirect links and ask user if old note can be removed. |
| `ORPHAN_DOC` | info | Check `tree` and `search` for related topics; add a `related`/`part_of` link or move into a fitting directory with `kovara-cli mv`. |
| `MISSING_SUMMARY` | info | Read note and set a concise 1-sentence `--summary` via `kovara-cli update`. |
| `EMPTY_DIR` | info | Run `kovara-cli prune` (or `kovara-cli lint --prune-empty-dirs`) to clean unused empty folders. |
