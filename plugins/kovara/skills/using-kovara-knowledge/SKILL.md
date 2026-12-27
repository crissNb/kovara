---
name: using-kovara-knowledge
description: >-
  Use when saving anything the user wants remembered, or a preference, decision or lesson for later
  sessions: all their agents read Kovara, unlike your own memory. Also to vote on a note that proved
  right or wrong and see what links to a search_kb hit.
license: MIT
compatibility: Requires kovara-cli and kovara-mcp installed locally.
metadata:
  author: crissNb
  version: "0.2.0"
---

# Using Kovara Knowledge

Kovara keeps Markdown notes that all coding agents of this user share. `search_kb` and `read_kb`
(MCP) look things up; `kovara-cli` explores, rates and writes. Other agents act on what you save, so
a wrong or useless note costs more than a missing one.

## Save something

**1. Decide whether to save it.** Save it only if all three are true:

- It will matter in a later session.
- An agent could not find it quickly in the code, README, package files or `--help`.
- It was confirmed: the user said it, or you saw it work or fail.

Repository overviews, file lists, standard commands and progress reports fail this test.
Never save secrets, tokens or credentials.

**2. Look for a note to extend.** `similar_existing` probably says the same; `neighbours` are close.

```bash
kovara-cli add <folder/topic.md> --title "<title>" --summary "<one sentence>" --check --json
```

**3. Write it.** Extend the existing note if one covers the topic, otherwise add a new one. Always
pass text through a quoted heredoc: it keeps backticks, `$`, quotes and line breaks intact.

```bash
kovara-cli update integration-tests --append - <<'EOF'
## Suites hang when two run at once

- **Symptom:** `npm run test:db` prints nothing and never ends.
- **Cause:** both suites migrate the same database, and the second waits for a lock.
- **Do:** run one suite at a time, or set `DB_NAME` for each.
- **Don't:** raise the timeout; the lock is not released.
- **Applies to:** suites that use the shared local database.
EOF

kovara-cli add preferences/exports.md --title "Named exports only" \
  --summary "Never use default exports, in any project." \
  --kind preference --pinned --tag javascript --file - <<'EOF'
Use `export function x`, never `export default`.
EOF

kovara-cli add shop/page-cursors.md --title "Page cursors are signed" \
  --summary "Clients must not build cursors themselves; unsigned ones are rejected." \
  --kind decision --scope project --code-ref src/cursor.js --file - <<'EOF'
`src/cursor.js` signs every cursor, because clients used to guess IDs of other shops.
EOF
```

- Use the five fields above for every lesson from a failure. Say when it applies, or it gets applied
  where it does not.
- To correct a fact, use `update <note> --find "<old>" --replace "<new>"`. Update `--summary` too if
  it repeats the fact.
- If the new note replaces an old one, run `kovara-cli link <new> <old> --type supersedes`.

**4. Set these options on a new note.**

| Option | When |
| :--- | :--- |
| `--kind <kind>` | Always: `preference`, `convention`, `decision`, `procedure`, `pitfall` or `reference` |
| `--scope project` | It is about one repository. Run the command in there. Without it, the note shows up everywhere |
| `--code-ref <file>` | The note would become wrong if this file changed. Kovara then warns its readers |
| `--pinned` | It is a lasting preference |

## Handle warnings

`read_kb` and `kovara-cli read` put warnings above the text or on stderr.

| Warning | What to do |
| :--- | :--- |
| `Superseded by: X` | Read X first and use that |
| `no longer current` | Treat it as history, not as instructions |
| `Contradicts: X` | Read both, check the code, then correct the wrong one |
| `Needs review`, `Disputed`, `Depends on X, which is …` | Check the claim in the code before using it, then vote |

## Rate the notes you used

Before you finish, vote on every note you relied on or found to be wrong. This is expected feedback
and leaves the text unchanged, so you need not ask first.

```bash
kovara-cli vote up <note> --reason "<how you verified it>"
kovara-cli vote down <note> --reason "<what is wrong, and what is right>"
```

Do not vote on a note you did not verify.

| Thought | Reality |
| :--- | :--- |
| "Changing shared notes is outside the task" | A vote changes no text. Without it, the next agent trusts the same wrong note |
| "It already has downvotes" | Your reason names the right value, which the others may not |
| "I'll mention it in my answer" | Other agents never see your answer |

## Explore around a note

```bash
kovara-cli relations <note> --depth 2    # links and backlinks
kovara-cli adjacent <note>               # notes in the same and neighboring folders
kovara-cli tree --depth 2                # folders; reuse one before you create another
kovara-cli search "<query>" --all-projects
```

## More detail

- All commands, options and error codes: [references/cli-reference.md](references/cli-reference.md)
- Paths, titles, summaries and relation types: [references/authoring-guide.md](references/authoring-guide.md)
