"""Splits notes into retrieval units: one per heading, smaller windows for long sections."""

from __future__ import annotations

from kovara.markdown import extract_sections
from kovara.models import KnowledgeDoc, SectionInfo

# bge-small, the default fastembed model, reads 512 tokens (about 2000 characters)
_WINDOW_CHARS = 1800
_OVERLAP_CHARS = 270


def _windows(section: SectionInfo) -> list[SectionInfo]:
    lines = section.body.split("\n")
    windows: list[SectionInfo] = []
    start = 0
    while start < len(lines):
        end, size = start, 0
        while end < len(lines) and (end == start or size + len(lines[end]) < _WINDOW_CHARS):
            size += len(lines[end]) + 1
            end += 1
        windows.append(
            section.model_copy(
                update={
                    "body": "\n".join(lines[start:end]),
                    "start_line": section.start_line + start,
                    "end_line": section.start_line + end - 1,
                }
            )
        )
        if end == len(lines):
            break
        overlap, next_start = 0, end
        while next_start - 1 > start and overlap + len(lines[next_start - 1]) < _OVERLAP_CHARS:
            next_start -= 1
            overlap += len(lines[next_start]) + 1
        start = next_start
    return windows


def split_note(doc: KnowledgeDoc) -> list[SectionInfo]:
    chunks: list[SectionInfo] = []
    for section in extract_sections(doc.raw, fallback_title=doc.title):
        chunks += [section] if len(section.body) <= _WINDOW_CHARS else _windows(section)
    return chunks


def contextual_text(
    *,
    path: str,
    title: str,
    aliases: list[str],
    summary: str,
    tags: list[str],
    breadcrumb: str,
    body: str,
) -> str:
    """Give an isolated section the context of its note, so it can be found on its own."""
    title = " / ".join((title, *aliases))
    return f"{path} | {title} | {summary} | {', '.join(tags)} | § {breadcrumb}\n{body}"
