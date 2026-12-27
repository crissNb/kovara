"""Low-level helpers for the append-only ``votes.jsonl`` ledger (callers hold the vault lock)."""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Collection
from pathlib import Path

from kovara.markdown import atomic_write_text, normalize_doc_path
from kovara.models import VoteEvent


def _lines(log_path: Path) -> list[str]:
    # Not splitlines(), which also splits at characters that JSON leaves inside a text
    return log_path.read_text(encoding="utf-8").split("\n")


def read_ledger(log_path: Path) -> list[VoteEvent]:
    """All readable vote events, oldest first."""
    try:
        lines = _lines(log_path)
    except FileNotFoundError:
        return []
    events: list[VoteEvent] = []
    for line in lines:
        with contextlib.suppress(ValueError):
            events.append(VoteEvent.model_validate_json(line))
    return events


def ledger_stamp(log_path: Path) -> str:
    """Changes whenever the ledger does."""
    try:
        st = log_path.stat()
    except FileNotFoundError:
        return ""
    return f"{st.st_mtime_ns}:{st.st_size}"


def append_ledger_line(log_path: Path, line: str) -> int:
    """Durably append one JSON line and return the previous file size for rollback."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        offset = fh.tell()
        fh.write(line + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    return offset


def migrate_ledger_path(
    log_path: Path,
    old_path: str,
    new_path: str,
    note_id: str | None = None,
    still_open: Collection[VoteEvent] = (),
) -> int:
    """Point every vote event recorded for ``old_path`` at ``new_path``, and at ``note_id``.

    When two notes become one, ``still_open`` holds the complaints nobody answered. They move to the
    end, since a later upvote answers a complaint, but upvotes on the other note did not mean these.
    """
    old_norm = normalize_doc_path(old_path)
    new_norm = normalize_doc_path(new_path)
    if old_norm == new_norm or not log_path.is_file():
        return 0

    updated = 0
    out_lines: list[str] = []
    open_lines: list[str] = []
    for line in _lines(log_path):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            data = json.loads(stripped)
            is_open = bool(still_open) and VoteEvent.model_validate(data) in still_open
        except ValueError:
            data, is_open = None, False
        if isinstance(data, dict) and data.get("path") == old_norm:
            data["path"] = new_norm
            if note_id:
                data["note_id"] = note_id
            updated += 1
            stripped = json.dumps(data, ensure_ascii=False)
        (open_lines if is_open else out_lines).append(stripped)
    if updated or open_lines:
        atomic_write_text(log_path, "\n".join(out_lines + open_lines) + "\n")
    return updated
