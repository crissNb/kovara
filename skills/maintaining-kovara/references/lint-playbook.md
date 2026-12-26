# Lint Issue Remediation Playbook

| Lint Code | Severity | Verification & Fix |
| :--- | :--- | :--- |
| `BROKEN_LINK` | error | Search vault for renamed target (`kovara-cli search`). Either `kovara-cli unlink` + `link` to the real path, create the missing note if warranted, or remove dead link. |
| `UNBOUND_PROJECT_SCOPE` | error | Inspect note body. If reusable everywhere, run `kovara-cli update <path> --scope global`. If repo-specific, run `kovara-cli update <path> --applies-to <host/owner/repo>`. |
| `NEEDS_REVIEW` | warning | Run `kovara-cli votes <path>` and read every downvote `--reason`. Verify against current codebase/docs, then revise (`update`), supersede (`add` + `link --type supersedes`), or ask user before `rm`. |
| `CONTRADICTION` | warning | Read both notes (`read`). Identify which fact is current, update or remove the stale claim, then `unlink` the `contradicts` edge (or convert to `supersedes`). |
| `STALE_ORIGIN_PATH` | warning | Check whether the directory moved to a git repo (bind `--applies-to <repo>`) or is obsolete (promote to `global` or ask user to archive/remove). |
| `DUPLICATE_TITLE` | warning | Compare both notes (`read`). Merge if redundant, or rename titles so each note's distinction is obvious in `search_kb`. |
| `SUPERSEDED_ACTIVE` | info | Check incoming backlinks (`kovara-cli relations <old>`) to see if anything still references the superseded note; redirect links and ask user if old note can be removed. |
| `ORPHAN_DOC` | info | Check `tree` and `search` for related topics; add a `related`/`part_of` link or move into a fitting directory with `kovara-cli mv`. |
| `MISSING_SUMMARY` | info | Read note and set a concise 1-sentence `--summary` via `kovara-cli update`. |
| `EMPTY_DIR` | info | Confirm directory has no hidden files needed by user, then remove empty directory. |
