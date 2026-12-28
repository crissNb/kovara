"""Which notes are current: status, validity dates and supersession chains."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime

from kovara.config import RecencyConfig
from kovara.models import KnowledgeDoc

# How much longer than others notes of a kind stay true. What someone prefers or once decided does
# not change with the code; steps, pitfalls and facts about tools do.
_LASTS_LONGER = {"preference": 4.0, "decision": 4.0, "convention": 2.0}


def lasting_factor(kind: str | None) -> float:
    return _LASTS_LONGER.get(kind or "", 1.0)


def _has_time(value: str | date | datetime) -> bool:
    if isinstance(value, datetime):
        return True
    if isinstance(value, date):
        return False
    text = value.strip()
    return len(text) > 10 and ("T" in text or " " in text)


def _as_utc_datetime(value: datetime | date | str) -> datetime | None:
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    return parse_time(value)


def _as_day_str(value: datetime | date | str) -> str:
    if isinstance(value, datetime):
        dt = value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
        return dt.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value.strip()[:10]


def _is_before(bound: str, ref: datetime | date | str) -> bool:
    if _has_time(bound) and _has_time(ref):
        b_dt = _as_utc_datetime(bound)
        r_dt = _as_utc_datetime(ref)
        if b_dt is not None and r_dt is not None:
            return b_dt < r_dt
    return bound[:10] < _as_day_str(ref)


def _is_after(bound: str, ref: datetime | date | str) -> bool:
    if _has_time(bound) and _has_time(ref):
        b_dt = _as_utc_datetime(bound)
        r_dt = _as_utc_datetime(ref)
        if b_dt is not None and r_dt is not None:
            return b_dt > r_dt
    return bound[:10] > _as_day_str(ref)


def inactive_reason(
    doc: KnowledgeDoc,
    today: str | None = None,
    *,
    as_of: datetime | date | str | None = None,
) -> str | None:
    """Explain why a note no longer (or not yet) applies, or return None if it is current."""
    ref: datetime | date | str
    if as_of is not None:
        ref = as_of
    elif today is not None:
        ref = today
    else:
        ref = date.today().isoformat()
    if doc.status != "active":
        return doc.status
    if doc.valid_until and _is_before(doc.valid_until, ref):
        label = doc.valid_until if _has_time(doc.valid_until) else doc.valid_until[:10]
        return f"expired on {label}"
    if doc.valid_from and _is_after(doc.valid_from, ref):
        label = doc.valid_from if _has_time(doc.valid_from) else doc.valid_from[:10]
        return f"not valid before {label}"
    return None


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def days_since_check(
    doc: KnowledgeDoc,
    *,
    as_of: datetime | date | str | None = None,
) -> float:
    """Days since anyone verified or changed the note."""
    checked = next(
        filter(None, map(parse_time, (doc.verified_at, doc.updated_at, doc.modified_at))), None
    )
    ref = _as_utc_datetime(as_of) if as_of is not None else datetime.now(UTC)
    if checked is None or ref is None:
        return 0.0
    return (ref - checked).total_seconds() / 86400


def days_overdue(
    doc: KnowledgeDoc,
    grace_days: int,
    *,
    as_of: datetime | date | str | None = None,
) -> float:
    """Days beyond the time that this note can be trusted without a check; pinned ones: 0.

    ``grace_days`` is that time for a note without a kind or votes. Confirmations make it up to
    twice as long, each one a little less. Being found or read often does not: a popular note is
    not a correct one.
    """
    if doc.pinned:
        return 0.0
    confirmed = 1.0 + min(1.0, math.log2(1 + doc.votes.up) / 4)
    trusted_days = grace_days * lasting_factor(doc.kind) * confirmed
    return max(0.0, days_since_check(doc, as_of=as_of) - trusted_days)


def is_stale(
    doc: KnowledgeDoc,
    grace_days: int,
    *,
    as_of: datetime | date | str | None = None,
) -> bool:
    return days_overdue(doc, grace_days, as_of=as_of) > 0


def recency_multiplier(
    doc: KnowledgeDoc,
    recency: RecencyConfig,
    *,
    grace_days: int,
    as_of: datetime | date | str | None = None,
    opened_count: int = 0,
) -> float:
    """Compute a retrieval recency multiplier under ``grace`` or ACT-R ``decay`` mode."""
    if recency.mode == "grace":
        return 0.85 + 0.15 * math.exp(-days_overdue(doc, grace_days, as_of=as_of) / 180)
    if recency.mode != "decay":
        raise ValueError(f"Unknown recency mode: {recency.mode!r}")
    if doc.pinned and recency.pinned_exempt:
        return 1.0

    event_kinds = {k.strip().lower() for k in recency.event_time_kinds if k.strip()}
    doc_kind = (doc.kind or "").strip().lower()
    use_event_time = recency.anchor == "occurred" or (doc_kind != "" and doc_kind in event_kinds)
    if use_event_time:
        anchor_dt = next(
            filter(
                None,
                map(
                    parse_time,
                    (
                        doc.occurred_at,
                        doc.valid_from,
                        doc.verified_at,
                        doc.updated_at,
                        doc.modified_at,
                    ),
                ),
            ),
            None,
        )
    elif recency.anchor == "verified":
        anchor_dt = next(
            filter(None, map(parse_time, (doc.verified_at, doc.updated_at, doc.modified_at))),
            None,
        )
    elif recency.anchor == "latest":
        timestamps = [
            ts
            for ts in map(
                parse_time,
                (doc.occurred_at, doc.valid_from, doc.verified_at, doc.updated_at, doc.modified_at),
            )
            if ts is not None
        ]
        anchor_dt = max(timestamps, default=None)
    else:
        raise ValueError(f"Unknown recency anchor: {recency.anchor!r}")

    ref = _as_utc_datetime(as_of) if as_of is not None else datetime.now(UTC)
    if anchor_dt is None or ref is None:
        return 1.0

    half_lives = {k.strip().lower(): v for k, v in recency.kind_half_lives.items()}
    base_half_life = max(1e-6, float(half_lives.get(doc_kind, recency.default_half_life_days)))
    floor = max(0.0, min(1.0, float(recency.floor)))
    alpha = max(0.0, float(recency.reinforcement_alpha))
    opened = max(0, int(opened_count))
    tau_eff = max(1e-6, base_half_life * (1.0 + alpha * math.log1p(opened)))
    days = max(0.0, (ref - anchor_dt).total_seconds() / 86400)
    return floor + (1.0 - floor) * (0.5 ** (days / tau_eff))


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
    *,
    as_of: datetime | date | str | None = None,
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
        elif reason := inactive_reason(doc, as_of=as_of):
            problems[doc.path] = reason
        elif doc.votes.needs_review:
            problems[doc.path] = "in need of review after downvotes"
        elif doc.path in contradicted:
            problems[doc.path] = f"contradicted by {contradicted[doc.path]}"
    return problems
