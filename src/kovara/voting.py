"""Upvote/downvote recording with decoupled timestamps, frontmatter sync, and vote ledger."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from kovara.agents import UNKNOWN_AGENT, known_name
from kovara.code_refs import renew_code_refs
from kovara.index import SearchIndex
from kovara.ledger import append_ledger_line, migrate_ledger_path, read_ledger
from kovara.locking import vault_file_lock
from kovara.markdown import body_hash, normalize_doc_path, utc_now_iso
from kovara.models import KnowledgeDoc, VoteDirection, VoteEvent
from kovara.secret_guard import reject_new_secrets
from kovara.vault import Vault
from kovara.vote_state import Verdict, VoteLedger, judge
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
        """Record an upvote or downvote without corrupting content `updated_at`.

        A voter who repeats what they just said about the same text is not counted again.
        """
        if direction not in ("up", "down"):
            raise ValueError(f"Invalid vote direction: {direction!r}")
        reason = (reason or "").strip() or None
        if direction == "down" and reason is None:
            raise ValueError("A downvote needs a reason so the next agent can check the claim.")
        return self._record(doc_path, direction, reason=reason, by=by, cwd=cwd)

    def resolve(
        self,
        doc_path: str,
        *,
        reason: str | None = None,
        by: str = UNKNOWN_AGENT,
        cwd: str | Path | None = None,
    ) -> tuple[KnowledgeDoc, VoteEvent]:
        """Settle all downvotes, for whoever corrected the note or found them to be wrong."""
        return self._record(doc_path, "resolve", reason=(reason or "").strip() or None, by=by, cwd=cwd)

    def _record(
        self,
        doc_path: str,
        direction: VoteDirection | Literal["resolve"],
        *,
        reason: str | None,
        by: str,
        cwd: str | Path | None,
    ) -> tuple[KnowledgeDoc, VoteEvent]:
        norm = normalize_doc_path(doc_path)
        workspace = detect_workspace(cwd) if cwd is not None else None
        if reason:
            reject_new_secrets(reason)

        # Ledger append + frontmatter update commit together: undo the append if the save fails
        with vault_file_lock(self.vault.config.lock_path):
            before = self.vault.read_for_update(norm)  # raises before the ledger is touched
            verdict = self.assess(before)
            event = VoteEvent(
                timestamp=utc_now_iso(),
                path=norm,
                note_id=before.id,
                direction=direction,
                reason=reason,
                by=by.strip() or UNKNOWN_AGENT,
                origin_repo=workspace.repo if workspace else None,
                content=body_hash(before.body),
            )
            if direction == "resolve" and not verdict.open:
                raise ValueError(f"{norm} has no open downvotes; nothing was changed.")
            event.repeated = direction != "resolve" and verdict.is_repeated(event)

            def _count(doc: KnowledgeDoc) -> None:
                if direction == "down":
                    doc.votes.down += 1
                    return
                if direction == "resolve":
                    doc.votes.resolved = doc.votes.down
                elif not event.repeated:
                    doc.votes.up += 1
                doc.verified_by = known_name(event.by)
                renew_code_refs(doc, workspace)

            if event.repeated and direction == "down":
                return before, event
            offset = None
            if not event.repeated:
                offset = append_ledger_line(self.log_path, event.model_dump_json(exclude_none=True))
            try:
                # Whoever upvotes or resolves has checked the note; a downvote leaves both
                # timestamps untouched
                saved = self.vault.mutate(
                    norm,
                    _count,
                    touch_updated=False,
                    touch_verified=direction != "down",
                    commit_message=f"kovara({by}): vote {direction} {norm}",
                    is_vote=True,
                )
            except BaseException:
                if offset is not None:
                    os.truncate(self.log_path, offset)
                raise

        self.assess(saved)
        if self.index is not None:
            self.index.sync(force=False)
        return saved, event

    def assess(self, doc: KnowledgeDoc, ledger: VoteLedger | None = None) -> Verdict:
        """Judge the votes on a note that was read from disk, and store the result in it."""
        ledger = ledger or VoteLedger(read_ledger(self.log_path))
        verdict = judge(doc, body_hash(doc.body), ledger.of(doc.path, doc.id))
        doc.votes.review = verdict.review
        doc.votes.recent_up, doc.votes.recent_down = verdict.recent_up, verdict.recent_down
        return verdict

    def migrate_path(self, old_path: str, new_path: str) -> int:
        """Rewrite historical vote entries from one note path to another."""
        with vault_file_lock(self.vault.config.lock_path):
            return migrate_ledger_path(self.log_path, old_path, new_path)

    def history(self, doc_path: str | None = None, limit: int = 50) -> list[VoteEvent]:
        """Read vote events in reverse chronological order."""
        events = read_ledger(self.log_path)
        if doc_path:
            path = normalize_doc_path(doc_path)
            note_id = self.vault.read(path).id if self.vault.exists(path) else None
            events = VoteLedger(events).of(path, note_id)
        return events[::-1][: max(1, limit)]
