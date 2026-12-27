"""Upvote/downvote recording with decoupled timestamps, frontmatter sync, and vote ledger."""

from __future__ import annotations

import json
import os
from pathlib import Path

from kovara.agents import UNKNOWN_AGENT, known_name
from kovara.code_refs import renew_code_refs
from kovara.index import SearchIndex
from kovara.ledger import append_ledger_line, migrate_ledger_path
from kovara.locking import vault_file_lock
from kovara.markdown import normalize_doc_path, utc_now_iso
from kovara.models import KnowledgeDoc, VoteDirection, VoteEvent
from kovara.secret_guard import reject_new_secrets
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
        by: str = UNKNOWN_AGENT,
        cwd: str | Path | None = None,
    ) -> tuple[KnowledgeDoc, VoteEvent]:
        """Record an upvote or downvote without corrupting content `updated_at`."""
        norm = normalize_doc_path(doc_path)
        workspace = detect_workspace(cwd) if cwd is not None else None

        if direction not in ("up", "down"):
            raise ValueError(f"Invalid vote direction: {direction!r}")
        reason = (reason or "").strip() or None
        if direction == "down" and reason is None:
            raise ValueError("A downvote needs a reason so the next agent can check the claim.")
        if reason:
            reject_new_secrets(reason)

        event = VoteEvent(
            timestamp=utc_now_iso(),
            path=norm,
            direction=direction,
            reason=reason,
            by=by.strip() or UNKNOWN_AGENT,
            origin_repo=workspace.repo if workspace else None,
        )

        def _count(doc: KnowledgeDoc) -> None:
            if direction == "up":
                doc.votes.up += 1
                doc.verified_by = known_name(event.by)
                renew_code_refs(doc, workspace)
            else:
                doc.votes.down += 1

        # Ledger append + frontmatter update commit together: undo the append if the save fails
        with vault_file_lock(self.vault.config.lock_path):
            self.vault.read_for_update(norm)  # raises before the ledger is touched
            offset = append_ledger_line(self.log_path, event.model_dump_json())
            try:
                # Upvote refreshes verified_at; downvote leaves both timestamps untouched
                saved = self.vault.mutate(
                    norm,
                    _count,
                    touch_updated=False,
                    touch_verified=(direction == "up"),
                    commit_message=f"kovara({by}): vote {direction} {norm}",
                    is_vote=True,
                )
            except BaseException:
                os.truncate(self.log_path, offset)
                raise

        if self.index is not None:
            self.index.sync(force=False)

        return saved, event

    def migrate_path(self, old_path: str, new_path: str) -> int:
        """Rewrite historical vote entries from one note path to another."""
        with vault_file_lock(self.vault.config.lock_path):
            return migrate_ledger_path(self.log_path, old_path, new_path)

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
