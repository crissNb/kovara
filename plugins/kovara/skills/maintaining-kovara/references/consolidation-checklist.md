# Merging, Splitting and Moving Notes

Agree on each merge, split or deletion with the user first.

## Merge two notes

```bash
kovara-cli read <from> && kovara-cli read <into> && kovara-cli votes <from>

# Brings over tags, links, votes and other names, corrects the backlinks, and removes <from>
kovara-cli merge <from> <into> --summary "<one sentence that covers both>" --content - <<'EOF'
<One text with everything that holds from both notes, each fact once>
EOF
```

Without `--content`, the text of `<from>` is added as its own section at the end. `--dry-run` shows
the merged note. A downvote on `<from>` stays open: correct what it complains about in the merged
text, then run `kovara-cli resolve <into> --reason "<what was corrected>"`.

## Replace an outdated note

```bash
kovara-cli supersede <new> <old> --note "<what changed>"
```

This keeps the old note for its history, and searches return the new one instead. For a note that
nothing replaced, use `kovara-cli archive <note>`; `--undo` brings it back.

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
