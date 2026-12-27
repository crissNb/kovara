---
name: maintaining-kovara
description: >-
  Use ONLY when the user explicitly asks to audit, clean up, or repair the Kovara vault:
  broken links, downvoted, stale, or duplicate notes.
disable-model-invocation: true
license: MIT
compatibility: Requires kovara-cli installed locally.
metadata:
  author: crissNb
  version: "0.2.0"
---

# Maintaining Kovara

Repair what is certain, and ask the user about everything that would remove or reinterpret what a
note says. Use `kovara-cli` for every change: editing files directly skips link and vote updates.

## What you may do without asking

| Do it now | Ask first |
| :--- | :--- |
| Point a broken link at the note's new path | Delete a note |
| Give an ambiguous `[[name]]` its full path | Merge notes or choose between contradicting ones |
| Write a missing summary from the note's text | Change what a note claims, unless you verified it in the code |
| `kovara-cli prune` (removes only empty folders, never notes) | Move many notes or change scope |
| Vote on a note you verified | Mark a note retracted or archived |

If the user is away, do the left column and list the right column as questions, each with your
recommendation.

## Steps

Copy this list and check off each step:

```
- [ ] 1. Snapshot: info, git status, lint
- [ ] 2. Links
- [ ] 3. Downvoted and contradicting notes
- [ ] 4. Scope and age
- [ ] 5. Duplicates, summaries, empty folders
- [ ] 6. Verify and report
```

**1. Snapshot.**

```bash
kovara-cli info --json    # look at git_enabled
kovara-cli lint --json    # {"issues": [...], "pruned_dirs": []}
kovara-cli consolidate    # what to correct, merge or archive, most important first
kovara-cli tree
```

If `git_enabled` is true, run `kovara-cli git commit -m "before maintenance"` so every change can be
undone. If it is false, tell the user that changes cannot be undone, and suggest
`kovara-cli git init`. Do not run it yourself.

**2. Links** (`BROKEN_LINK`, `AMBIGUOUS_LINK`). Search for the note under its new name. Then fix the
link where it is written:

```bash
# [[wikilink]] in the text
kovara-cli update <note> --find "[[old/path]]" --replace "[[new/path]]"
# relation in the frontmatter
kovara-cli unlink <note> <old> && kovara-cli link <note> <new> --type <same type>
```

**3. Downvoted and contradicting notes** (`NEEDS_REVIEW`, `DISPUTED`, `CONTRADICTION`,
`SUPERSEDED_ACTIVE`, `STALE_DEPENDENCY`). Read the note and `kovara-cli votes <note>`, and check the
claim where possible. Recommend one of: correct it, replace it with a newer note
(`kovara-cli supersede <new> <old>`), archive it, or delete it.

**4. Scope and age** (`UNBOUND_PROJECT_SCOPE`, `STALE_ORIGIN_PATH`, `STALE_UNVERIFIED`). For a project
that moved, run `kovara-cli update <note> --refresh-origin --cwd <new folder>`. Vote up an old note
only after you verified it.

**5. Duplicates, dates, summaries, empty folders** (`DUPLICATE_TITLE`, `SIMILAR_DOCS`, `ORPHAN_DOC`,
`RELATIVE_DATE`, `MISSING_SUMMARY`, `EMPTY_DIR`). Same title does not mean same content: read both before you recommend
a merge. Link orphans to related notes. Run `kovara-cli prune`.

**6. Verify and report.** Run `kovara-cli lint --json` again. Report what you changed, the open
questions with your recommendations, and the issue counts before and after.

## More detail

- Every lint code and its fix: [references/lint-playbook.md](references/lint-playbook.md)
- How to merge, replace, split and move notes (`merge`, `supersede`, `archive`): [references/consolidation-checklist.md](references/consolidation-checklist.md)
