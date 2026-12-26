"""Upvote/downvote recording with frontmatter sync and append-only JSONL audit ledger."""

from __future__ import annotations

import json
from pathlib import Path

from kovara.index import SearchIndex
from kovara.markdown import normalize_doc_path, utc_now_iso
from kovara.models import KnowledgeDoc, VoteDirection, VoteEvent
from kovara.vault import Vault
from kovara.workspace import detect_workspace


class VoteStore:
    """Manages knowledge voting on Markdown frontmatter + append-only vote ledger."""

    def __init__(self, vault: Vault, index: SearchIndex | None = None) -> None:
        self.vault = vault
        self.index = index
        self.log_path = vault.config.votes_log_path

    def vote(
        self,
        doc_path: str,
        direction: VoteDirection,
        *,
        reason: str | None = None,
        by: str = "agent",
        cwd: str | Path | None = None,
    ) -> tuple[KnowledgeDoc, VoteEvent]:
        """Record an upvote or downvote on a document and persist both frontmatter and log."""
        norm = normalize_doc_path(doc_path)
        doc = self.vault.read(norm)

        if direction == "up":
            doc.votes.up += 1
        elif direction == "down":
            doc.votes.down += 1
        else:
            raise ValueError(f"Invalid vote direction: {direction!r}")

        saved = self.vault.save_doc(doc)

        origin_repo = None
        if cwd is not None:
            origin_repo = detect_workspace(cwd).repo

        event = VoteEvent(
            timestamp=utc_now_iso(),
            path=saved.path,
            direction=direction,
            reason=reason.strip() if reason and reason.strip() else None,
            by=by.strip() or "agent",
            origin_repo=origin_repo,
        )
        self.vault.config.ensure_dirs()
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(event.model_dump_json() + "\n")

        if self.index is not None:
            self.index.sync(force=False)

        return saved, event

    def history(self, doc_path: str | None = None, limit: int = 50) -> list[VoteEvent]:
        """Read vote events in reverse chronological order."""
        if not self.log_path.is_file():
            return []
        norm_filter = normalize_doc_path(doc_path) if doc_path else None
        events: list[VoteEvent] = []
        for line in self.log_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
                ev = VoteEvent.model_validate(data)
            except (ValueError, KeyError):
                continue
            if norm_filter is None or ev.path == norm_filter:
                events.append(ev)
        events.reverse()
        return events[: max(1, limit)]
