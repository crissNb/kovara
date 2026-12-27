"""Changes to part of a note's body, so agents need not send the whole text back."""

from __future__ import annotations

from kovara.markdown import extract_sections, heading_level, same_heading
from kovara.models import KnowledgeDoc, SectionInfo


def _section_to_edit(doc: KnowledgeDoc, query: str) -> SectionInfo:
    """Unlike reading, editing never guesses: exactly one heading must have this name."""
    sections = extract_sections(doc.raw, fallback_title=doc.title)
    found = [s for s in sections if same_heading(s.heading, query)]
    if len(found) != 1:
        found = [s for s in sections if same_heading(s.breadcrumb, query)] or found
    if len(found) == 1:
        return found[0]
    if found:
        choices = ", ".join(repr(s.breadcrumb) for s in found)
        raise ValueError(
            f"{len(found)} sections of {doc.path} are called {query!r}. "
            f"Use the full heading path: {choices}"
        )
    raise ValueError(
        f"Section {query!r} not found in {doc.path}. "
        f"Available headings: {', '.join(s.heading for s in sections) or '(none)'}"
    )


def _replace_once(text: str, find: str, replacement: str, where: str) -> str:
    count = text.count(find) if find else 0
    if count == 0:
        raise ValueError(
            f"Text to replace not found in {where}: {find!r}. It must match exactly, including "
            "spaces and line breaks. Title, summary and tags have their own options."
        )
    if count > 1:
        raise ValueError(
            f"Text to replace occurs {count} times in {where}. Include more of the surrounding text."
        )
    return text.replace(find, replacement)


def _append(text: str, addition: str) -> str:
    base, addition = text.rstrip("\n"), addition.strip("\n")
    return f"{base}\n\n{addition}\n" if base else f"{addition}\n"


def edit_body(
    doc: KnowledgeDoc,
    *,
    content: str | None = None,
    append: str | None = None,
    find: str | None = None,
    replace: str | None = None,
    section: str | None = None,
) -> str:
    """The new body after replacing, appending or one exact find-and-replace.

    With ``section`` only that heading and its subsections change; its heading line stays unless
    ``content`` starts with a heading of the same level.
    """
    if sum(option is not None for option in (content, append, find)) != 1:
        raise ValueError("Pass exactly one of: new content, text to append, or text to find.")
    if (find is None) != (replace is None):
        raise ValueError("Text to find and its replacement belong together.")

    if section is None:
        if content is not None:
            return content
        if append is not None:
            return _append(doc.body, append)
        return _replace_once(doc.body, find or "", replace or "", doc.path)

    target = _section_to_edit(doc, section)
    lines = doc.body.splitlines(keepends=True)
    frontmatter_lines = len(doc.raw.splitlines()) - len(lines)
    start = target.start_line - 1 - frontmatter_lines
    end = target.end_line - frontmatter_lines
    before, part, after = lines[:start], lines[start:end], lines[end:]
    text = "".join(part)

    if append is not None:
        new = _append(text, append)
    elif find is not None:
        new = _replace_once(text, find, replace or "", f"section {target.breadcrumb!r}")
    else:
        new = (content or "").strip("\n") + "\n"
        level = heading_level(part[0])
        if level and heading_level(new.splitlines()[0]) != level:
            new = f"{part[0].rstrip()}\n\n{new}"
    return "".join(before) + new.rstrip("\n") + ("\n\n" if after else "\n") + "".join(after)
