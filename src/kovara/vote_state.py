"""What the votes on a note say today: which complaints are open and how much each vote counts."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from kovara.lifecycle import lasting_factor, parse_time
from kovara.models import KnowledgeDoc, ReviewState, VoteEvent

_HALF_LIFE_DAYS = 180.0
_OTHER_TEXT_FACTOR = 0.5  # for votes on a text that has been changed since
_REPEATED_WITHIN = timedelta(days=1)


def now() -> datetime:
    return datetime.now(UTC)


def _reference_time(at: datetime | None) -> datetime:
    if at is None:
        return now()
    return at.astimezone(UTC) if at.tzinfo else at.replace(tzinfo=UTC)


def remaining_weight(since: datetime, kind: str | None, at: datetime | None = None) -> float:
    """Votes lose half their weight every 180 days, later for kinds of notes that last longer.

    https://www.evanmiller.org/bayesian-average-ratings.html
    """
    reference = _reference_time(at)
    days = max(0.0, (reference - since).total_seconds() / 86400)
    return 0.5 ** (days / (_HALF_LIFE_DAYS * lasting_factor(kind)))


class VoteLedger:
    """All vote events, by note."""

    def __init__(self, events: Iterable[VoteEvent]) -> None:
        self._by_id: dict[str, list[tuple[int, VoteEvent]]] = defaultdict(list)
        self._by_path: dict[str, list[tuple[int, VoteEvent]]] = defaultdict(list)
        for entry in enumerate(events):
            self._by_path[entry[1].path].append(entry)
            if entry[1].note_id:
                self._by_id[entry[1].note_id].append(entry)

    @property
    def paths(self) -> set[str]:
        return set(self._by_path)

    @property
    def note_ids(self) -> set[str]:
        return set(self._by_id)

    def of(self, path: str, note_id: str | None) -> list[VoteEvent]:
        """Events of one note, oldest first. Its id counts more than its path, which may change."""
        entries = dict(self._by_id.get(note_id, ())) if note_id else {}
        entries |= {
            i: event
            for i, event in self._by_path.get(path, ())
            if note_id is None or event.note_id in (None, note_id)
        }
        return [entries[i] for i in sorted(entries)]


@dataclass(slots=True)
class Verdict:
    review: ReviewState = ""
    recent_up: float = 0.0  # votes, weighted by age
    recent_down: float = 0.0
    # Complaints nobody answered; each holds the votes of one voter on one text
    open: list[list[VoteEvent]] = field(default_factory=list)
    upvotes: list[VoteEvent] = field(default_factory=list)  # since the last complaint

    @property
    def reasons(self) -> list[str]:
        """Of the open complaints, newest first."""
        return [e.reason for group in reversed(self.open) for e in reversed(group) if e.reason]

    def is_repeated(self, vote: VoteEvent) -> bool:
        """Whether this vote adds nothing to what the same voter just said about the same text."""
        if vote.direction == "up":
            return any(_same_voter(vote, earlier) for earlier in self.upvotes)
        return any(
            _same_voter(vote, group[0]) and vote.reason in [e.reason for e in group]
            for group in self.open
        )


def _time_of(event: VoteEvent, fallback: datetime | None = None) -> datetime:
    return parse_time(event.timestamp) or (now() if fallback is None else fallback)


def _same_voter(
    vote: VoteEvent, earlier: VoteEvent, fallback: datetime | None = None
) -> bool:
    return (
        vote.by == earlier.by
        and vote.content == earlier.content
        and _time_of(vote, fallback) - _time_of(earlier, fallback) < _REPEATED_WITHIN
    )


def judge(
    doc: KnowledgeDoc,
    text: str,
    events: list[VoteEvent],
    at: datetime | None = None,
) -> Verdict:
    """Combine the dated events of a note with its counts; ``text`` is its ``body_hash``.

    An upvote or an edit from before a downvote says nothing about it, but a later upvote answers
    one downvote and ``resolve`` settles all. After an edit of the text, older downvotes may no
    longer apply, so they only make the note disputed.
    """
    reference = _reference_time(at)
    verdict = Verdict()
    weights = {"up": 0.0, "down": 0.0}

    # Counts without an event come from another computer: the ledger is not part of the vault
    counted = {"up": doc.votes.up, "down": doc.votes.down}
    for event in events:
        if event.direction in counted:
            counted[event.direction] -= 1
    undated = {direction: max(0, count) for direction, count in counted.items()}
    answered = max(undated["up"], doc.votes.resolved)
    undated_time = parse_time(doc.updated_at) or reference
    weight = remaining_weight(undated_time, doc.kind, at=reference)
    weights["up"] += undated["up"] * weight
    weights["down"] += max(0, undated["down"] - doc.votes.resolved) * weight
    verdict.open = [
        [VoteEvent(timestamp=doc.updated_at or "", path=doc.path, direction="down", content=text)]
        for _ in range(undated["down"] - answered)
    ]

    def on_this_text(event: VoteEvent) -> bool:
        if event.content is not None:
            return event.content == text
        edited = parse_time(doc.updated_at)
        return edited is None or edited <= _time_of(event, reference)

    for event in events:
        if event.direction == "resolve":
            verdict.open.clear()
            verdict.upvotes.clear()
            weights["down"] = 0.0
            continue
        if event.direction == "up":
            repeated = any(_same_voter(event, earlier, reference) for earlier in verdict.upvotes)
            verdict.upvotes.append(event)
            if not repeated and verdict.open:
                verdict.open.pop(0)
        else:
            verdict.upvotes.clear()
            group = next(
                (g for g in verdict.open if _same_voter(event, g[0], reference)),
                None,
            )
            repeated = group is not None
            if group is None:
                verdict.open.append(group := [])
            group.append(event)
        if not repeated:
            weight = remaining_weight(_time_of(event, reference), doc.kind, at=reference)
            weights[event.direction] += weight * (1.0 if on_this_text(event) else _OTHER_TEXT_FACTOR)

    verdict.recent_up, verdict.recent_down = weights["up"], weights["down"]
    on_text = sum(on_this_text(group[-1]) for group in verdict.open)
    verdict.review = "needs_review" if on_text >= 2 else "disputed" if verdict.open else ""
    return verdict
