"""Compact session brief: what an agent should know about the vault before its first turn."""

from __future__ import annotations

import json

from kovara.index import SearchIndex
from kovara.models import KnowledgeDoc, WorkspaceIdentity
from kovara.team import TeamNotes

_CHARS_PER_TOKEN = 4
_MAX_PER_GROUP = 8
_MAX_LINE = 180


def _note_line(doc: KnowledgeDoc) -> str:
    # Full paths of team notes are long; the rest of the line should not suffer from that
    limit = _MAX_LINE + (len(doc.path) if doc.path.startswith("/") else 0)
    badge = "[needs review] " if doc.votes.needs_review else "[disputed] " if doc.votes.disputed else ""
    summary = f": {doc.summary}" if doc.summary else ""
    line = " ".join(f"- {badge}{doc.path} — {doc.title}{summary}".split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def _render(
    head: str, groups: list[tuple[str, list[str], int]], shown: list[int], tail: str
) -> str:
    parts = [head]
    for (title, lines, total), count in zip(groups, shown, strict=True):
        if count:
            more = f"\n(+{total - count} more)" if total > count else ""
            parts.append(f"## {title}\n" + "\n".join(lines[:count]) + more)
    parts.append(tail)
    return "\n\n".join(parts)


def build_brief(
    index: SearchIndex, workspace: WorkspaceIdentity | None, *, max_tokens: int = 500
) -> str:
    """Return a Markdown brief within ``max_tokens`` (estimated), or "" for an empty vault."""
    overview = index.overview(workspace)
    team = TeamNotes(index.config)
    theirs, notice = team.notes(workspace), team.notice(workspace)
    if not overview.folders and not overview.project and not theirs:
        return notice

    head = (
        "# Kovara knowledge base\n"
        "Notes that the user and their agents saved in earlier sessions. "
        "Check them against the code before relying on them."
    )
    if workspace and (name := workspace.repo or workspace.project_name):
        head += f"\nWorkspace: {name}"
    cwd = f", cwd={json.dumps(workspace.cwd, ensure_ascii=False)}" if workspace else ""
    folders = ", ".join(f"{name} ({count})" for name, count in overview.folders[:10])
    tail = (f"Shared folders: {folders}\n" if folders else "") + (
        f"Full note: `read_kb(path)`. Anything else: `search_kb(query{cwd})`, "
        "useful before unfamiliar work or a design decision."
    ) + (f"\n{notice}" if notice else "")

    groups = [
        (title, [_note_line(d) for d in docs[:_MAX_PER_GROUP]], len(docs))
        for title, docs in (
            ("This repository", overview.project),
            ("Always relevant (pinned)", overview.pinned),
            ("Team notes of this repository, not written by the user", theirs),
        )
    ]
    # Alternate between groups so a long one cannot push the other out of the budget
    budget = max_tokens * _CHARS_PER_TOKEN
    shown = [0] * len(groups)
    brief = _render(head, groups, shown, tail)
    for rank in range(_MAX_PER_GROUP):
        for i, (_, lines, _) in enumerate(groups):
            if rank < len(lines) and shown[i] == rank:
                attempt = [n + (j == i) for j, n in enumerate(shown)]
                candidate = _render(head, groups, attempt, tail)
                if len(candidate) <= budget:
                    shown, brief = attempt, candidate
    return brief
