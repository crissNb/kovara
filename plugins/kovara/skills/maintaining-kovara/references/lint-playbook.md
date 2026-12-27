# Lint Issue Remediation Playbook

| Lint Code | Severity | Verification & Fix |
| :--- | :--- | :--- |
| `BROKEN_LINK` | error | Search for the note under a new name. For a `[[wikilink]]` in the text: `kovara-cli update <note> --find "[[old]]" --replace "[[new]]"`. For a frontmatter relation: `unlink`, then `link`. If the target is gone for good, ask whether to remove the link. |
| `UNBOUND_PROJECT_SCOPE` | error | Inspect note body. If reusable everywhere, `kovara-cli update <path> --scope global`. If repo-specific, `kovara-cli update <path> --applies-to <host/owner/repo>`. |
| `NEEDS_REVIEW` | warning | Run `kovara-cli votes <path>` and read every downvote `--reason`. Verify against current codebase/docs, then revise (`update`) and settle the downvotes (`kovara-cli resolve <path> --reason "<what was corrected>"`), supersede (`add` + `link --type supersedes`), or ask user before `rm`. |
| `AMBIGUOUS_LINK` | warning | Several notes have this file name. Pick the right one from `candidates` and write its full path: `kovara-cli update <note> --find "[[name]]" --replace "[[folder/name]]"`. |
| `CONTRADICTION` | warning | Read both notes (`read`). Identify which fact is current, update or remove the stale claim, then `unlink` the `contradicts` edge (or convert to `supersedes`). |
| `STALE_ORIGIN_PATH` | warning | If the project moved: `kovara-cli update <note> --refresh-origin --cwd <new folder>`. If it no longer exists, ask whether to make the note `global` or archive it (`--status archived`). |
| `STALE_CODE_REF` | warning | Run the `git diff` from the message in the note's repository and compare. If the note still holds, `kovara-cli vote up <note> --cwd <repository>`. If not, correct it with `update`. For a file that was moved or deleted, set the new one with `update --code-ref <file>` (`--code-ref ""` removes them). |
| `DUPLICATE_TITLE` | warning | Compare both notes (`read`). Merge if redundant, or rename titles so each note's distinction is obvious in `search_kb`. |
| `DISPUTED` | info | An open downvote, or several from before the last edit. Inspect `kovara-cli votes <path>` and check the claim. If the note is right, `vote up`; if not, `update` it, then `kovara-cli resolve <path>`. |
| `VOTE_LEDGER_DRIFT` | info | The counts in the note and in the vote history differ. Normal after `git restore` or when votes were cast on another computer; Kovara handles both. Only correct `votes:` by hand if someone edited it by mistake. |
| `STALE_UNVERIFIED` | info | Note unverified past `freshness.stale_days`; confirm still valid (`vote up`), revise (`update`), mark timeless (`update --pinned`), or ask user to remove. |
| `SIMILAR_DOCS` | info | High topic overlap between two differently titled notes; compare both and merge, clarify boundaries, or cross-link. |
| `STALE_DEPENDENCY` | warning | Read the note and the dependency named in the message. If the note still holds, point `depends_on` at the current note; otherwise revise it. |
| `SUPERSESSION_CYCLE` | error | Notes supersede each other in a circle, so search cannot tell which is newest. `unlink` the `supersedes` edge that points from the older to the newer note. |
| `SUPERSEDED_ACTIVE` | info | Check incoming backlinks (`kovara-cli relations <old>`) to see if anything still references the superseded note; redirect links and ask user if old note can be removed. |
| `LOW_UTILITY_NOISE` | info | Searches keep finding this note but nobody opens it. Read it: if it matches too much, make `--title` and `--summary` more specific; if another note covers it, merge; if it is no use, ask whether to archive it. Leave it if the summary alone gives the answer. |
| `RELATIVE_DATE` | info | Words like "yesterday" mean nothing later. Work out the date from `created_at` or `kovara-cli git history <path>`, then `kovara-cli update <path> --find "yesterday" --replace "on 2026-05-31"`. Leave it if it is part of a quote or an example. |
| `VERBOSE_NOTE` | info | Over 200 lines. Cut what a reader does not need, or split it into notes about one topic each and `link` them with `--type part_of`. |
| `ORPHAN_DOC` | info | Check `tree` and `search` for related topics; add a `related`/`part_of` link or move into a fitting directory with `kovara-cli mv`. |
| `MISSING_SUMMARY` | info | Read note and set a concise 1-sentence `--summary` via `kovara-cli update`. |
| `EMPTY_DIR` | info | Run `kovara-cli prune` (or `kovara-cli lint --prune-empty-dirs`) to clean unused empty folders. |
| `MALFORMED_FRONTMATTER` | error | Kovara does not rewrite such a note. Show the user the reported line and the corrected YAML, and fix it by hand once they agree. |
| `SECRET_DETECTED` | error | Tell the user which note and line, without repeating the value. They must revoke the credential first; then remove it from the note and, with git history, from old commits. |
| `EXTERNAL_SYMLINK` | warning | Kovara ignores links that lead out of the vault. Ask whether to copy the content into the vault or remove the link. |
