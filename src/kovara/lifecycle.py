"""Which notes are current: status, validity dates and supersession chains."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime

from kovara.models import KnowledgeDoc

# How much longer than others notes of a kind stay true. What someone prefers or once decided does
# not change with the code; steps, pitfalls and facts about tools do.
_LASTS_LONGER = {"preference": 4.0, "decision": 4.0, "convention": 2.0}


def lasting_factor(kind: str | None) -> float:
    return _LASTS_LONGER.get(kind or "", 1.0)


def inactive_reason(doc: KnowledgeDoc, today: str | None = None) -> str | None:
    """Explain why a note no longer (or not yet) applies, or return None if it is current."""
    today = today or date.today().isoformat()
    if doc.status != "active":
        return doc.status
    if doc.valid_until and doc.valid_until[:10] < today:
        return f"expired on {doc.valid_until[:10]}"
    if doc.valid_from and doc.valid_from[:10] > today:
        return f"not valid before {doc.valid_from[:10]}"
    return None


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def days_since_check(doc: KnowledgeDoc) -> float:
    """Days since anyone verified or changed the note."""
    checked = next(
        filter(None, map(parse_time, (doc.verified_at, doc.updated_at, doc.modified_at))), None
    )
    return (datetime.now(UTC) - checked).total_seconds() / 86400 if checked else 0.0


def days_overdue(doc: KnowledgeDoc, grace_days: int) -> float:
    """Days beyond the time that this note can be trusted without a check; pinned ones: 0.

    ``grace_days`` is that time for a note without a kind or votes. Confirmations make it up to
    twice as long, each one a little less. Being found or read often does not: a popular note is
    not a correct one.
    """
    if doc.pinned:
        return 0.0
    confirmed = 1.0 + min(1.0, math.log2(1 + doc.votes.up) / 4)
    trusted_days = grace_days * lasting_factor(doc.kind) * confirmed
    return max(0.0, days_since_check(doc) - trusted_days)


def is_stale(doc: KnowledgeDoc, grace_days: int) -> bool:
    return days_overdue(doc, grace_days) > 0


def current_heads(
    supersedes: Iterable[tuple[str, str]], is_visible: Callable[[str], bool]
) -> dict[str, str]:
    """Map each superseded note to the newest visible note that replaces it, across chains.

    ``supersedes`` holds ``(newer, older)`` pairs. Notes in a cycle have no newest note, and notes
    whose replacements are all hidden stay current; neither appears in the result.
    """
    newer_by_old: dict[str, list[str]] = {}
    for newer, older in supersedes:
        if newer != older:
            newer_by_old.setdefault(older, []).append(newer)

    heads: dict[str, str] = {}
    for start in newer_by_old:
        seen = {start}
        level = [start]
        best: str | None = None
        while level:
            successors = sorted({n for p in level for n in newer_by_old.get(p, ()) if n not in seen})
            if visible := [n for n in successors if is_visible(n)]:
                best = visible[0]
            seen.update(successors)
            level = successors
        # A cycle leads back to the start, so neither note is newer than the other
        if best is not None and not _reaches(newer_by_old, best, start):
            heads[start] = best
    return heads


def _reaches(newer_by_old: dict[str, list[str]], start: str, goal: str) -> bool:
    seen: set[str] = set()
    stack = [start]
    while stack:
        for newer in newer_by_old.get(stack.pop(), ()):
            if newer == goal:
                return True
            if newer not in seen:
                seen.add(newer)
                stack.append(newer)
    return False


def supersession_cycles(supersedes: Iterable[tuple[str, str]]) -> list[str]:
    """Notes that directly or indirectly supersede themselves."""
    newer_by_old: dict[str, list[str]] = {}
    for newer, older in supersedes:
        newer_by_old.setdefault(older, []).append(newer)
    return sorted(p for p in newer_by_old if _reaches(newer_by_old, p, p))


def outdated_notes(
    docs: Iterable[KnowledgeDoc],
    edges: Iterable[tuple[str, str, str]],
    exists: Callable[[str], bool],
) -> dict[str, str]:
    """Map each of ``docs`` that should not be built upon to the reason.

    ``edges`` holds ``(source, type, target)`` relations.
    """
    edges = list(edges)
    heads = current_heads([(s, t) for s, kind, t in edges if kind == "supersedes"], exists)
    contradicted = {t: s for s, kind, t in edges if kind == "contradicts"}
    problems: dict[str, str] = {}
    for doc in docs:
        if doc.path in heads:
            problems[doc.path] = f"superseded by {heads[doc.path]}"
        elif reason := inactive_reason(doc):
            problems[doc.path] = reason
        elif doc.votes.needs_review:
            problems[doc.path] = "in need of review after downvotes"
        elif doc.path in contradicted:
            problems[doc.path] = f"contradicted by {contradicted[doc.path]}"
    return problems
