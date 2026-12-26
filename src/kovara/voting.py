"""Upvote/downvote recording with decoupled timestamps, frontmatter sync, and vote ledger."""

from __future__ import annotations

import json
from pathlib import Path

from kovara.index import SearchIndex
from kovara.markdown import atomic_write_text, normalize_doc_path, utc_now_iso, vault_file_lock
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
        """Record an upvote or downvote without corrupting content `updated_at`."""
        norm = normalize_doc_path(doc_path)
        origin_repo = detect_workspace(cwd).repo if cwd is not None else None

        doc = self.vault.read(norm)
        if direction == "up":
            doc.votes.up += 1
        elif direction == "down":
            doc.votes.down += 1
        else:
            raise ValueError(f"Invalid vote direction: {direction!r}")

        # Upvote refreshes verified_at; downvote leaves both updated_at & verified_at untouched
        saved = self.vault.save_doc(
            doc,
            touch_updated=False,
            touch_verified=(direction == "up"),
            commit_message=f"kovara({by}): vote {direction} {norm}",
            is_vote=True,
        )

        event = VoteEvent(
            timestamp=utc_now_iso(),
            path=saved.path,
            direction=direction,
            reason=reason.strip() if reason and reason.strip() else None,
            by=by.strip() or "agent",
            origin_repo=origin_repo,
        )
        self.vault.config.ensure_dirs()
        with vault_file_lock(self.vault.config.lock_path), self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(event.model_dump_json() + "\n")

        if self.index is not None:
            self.index.sync(force=False)

        return saved, event

    def migrate_path(self, old_path: str, new_path: str) -> int:
        """Update historical vote entries when a document is moved via `kovara mv`."""
        if not self.log_path.is_file():
            return 0
        old_norm = normalize_doc_path(old_path)
        new_norm = normalize_doc_path(new_path)
        if old_norm == new_norm:
            return 0

        updated_count = 0
        with vault_file_lock(self.vault.config.lock_path):
            lines = self.log_path.read_text(encoding="utf-8").splitlines()
            out_lines: list[str] = []
            for line in lines:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    data = json.loads(stripped)
                    if data.get("path") == old_norm:
                        data["path"] = new_norm
                        updated_count += 1
                        out_lines.append(json.dumps(data, ensure_ascii=False))
                    else:
                        out_lines.append(stripped)
                except ValueError:
                    out_lines.append(stripped)
            if updated_count:
                atomic_write_text(self.log_path, "\n".join(out_lines) + "\n")
        return updated_count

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
