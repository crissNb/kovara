# Merging, Splitting and Moving Notes

Agree on each merge, split or deletion with the user first.

## Merge two notes

```bash
kovara-cli read <keep> --json               # note its content_hash
kovara-cli read <remove> --json
kovara-cli relations <remove>               # who links to the note that goes away

# 1. Bring over what is missing; the hash protects edits made in the meantime
kovara-cli update <keep> --expected-hash <content_hash> --append - <<'EOF'
## <Heading>

<Text from the other note that is not covered yet>
EOF

# 2. Either keep the old note as history (search then returns the new one instead) ...
kovara-cli link <keep> <remove> --type supersedes
# ... or delete it, after pointing its backlinks at <keep>
kovara-cli rm <remove> --dry-run
kovara-cli rm <remove>
```

Prefer `supersedes` when other notes link to the old one or its history matters.

## Split a note

Split when parts have different scopes (a personal preference next to one repository's deploy steps)
or when agents only ever need one part. Add the new note, remove that part from the old one, and link
them with `related` or `part_of`.

## Move or rename

- `kovara-cli mv <note> <new path>` rewrites links and vote history. The shell's `mv` does not.
- Folders group topics, not repositories or dates. Reuse a folder before you create one.
- Split a folder once it holds more than about 15 notes on clearly different topics.

## Undo

With git history (`git_enabled` in `kovara-cli info --json`):

```bash
kovara-cli git history <note> --patch
kovara-cli git restore <revision> <note> --dry-run   # shows the changes
kovara-cli git restore <revision> <note>
```
