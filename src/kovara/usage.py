"""Counts of how often each note was found by a search and opened, per day.

They stay in the local index database: writing them into the notes would change files on every
search. Losing them does no harm, and counting never delays or fails a search.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from kovara.config import KovaraConfig

_KEEP_DAYS = 365


class UsageLog:
    def __init__(
        self,
        config: KovaraConfig,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = config
        self._now = now

    def _today(self, as_of: date | datetime | None = None) -> date:
        if as_of is not None:
            if isinstance(as_of, datetime):
                return (as_of.astimezone(UTC) if as_of.tzinfo else as_of).date()
            return as_of
        if self._now is not None:
            current = self._now()
            return (current.astimezone(UTC) if current.tzinfo else current).date()
        return date.today()

    def _run(self, *statements: tuple[str, list[tuple[object, ...]]]) -> list[tuple]:
        """Rows of the last statement; nothing happens if the database is busy or missing."""
        rows: list[tuple] = []
        with contextlib.suppress(sqlite3.Error):
            uri = f"{self.config.db_path.as_uri()}?mode=rw"
            conn = sqlite3.connect(uri, uri=True, timeout=0.1)
            with contextlib.closing(conn), conn:
                for sql, parameters in statements:
                    for values in parameters:
                        rows = conn.execute(sql, values).fetchall()
        return rows

    def record(self, event: Literal["found", "opened"], paths: Iterable[str]) -> None:
        if not self.config.usage.track:
            return
        today = self._today()
        count = f"""
            INSERT INTO doc_usage (day, path, {event}) VALUES (?, ?, 1)
            ON CONFLICT (day, path) DO UPDATE SET {event} = {event} + 1
        """
        oldest = today - timedelta(days=_KEEP_DAYS)
        self._run(
            (count, [(today.isoformat(), path) for path in paths]),
            ("DELETE FROM doc_usage WHERE day < ?", [(oldest.isoformat(),)]),
        )

    def rename(self, old_path: str, new_path: str) -> None:
        self._run(("UPDATE OR REPLACE doc_usage SET path = ? WHERE path = ?", [(new_path, old_path)]))

    def daily(
        self, days: int, *, as_of: date | datetime | None = None
    ) -> list[tuple[str, str, int, int]]:
        """Day, path, times found and times opened in the last ``days`` days."""
        since = (self._today(as_of) - timedelta(days=days)).isoformat()
        return self._run(
            ("SELECT day, path, found, opened FROM doc_usage WHERE day > ?", [(since,)])
        )

    def totals(self, days: int) -> dict[str, tuple[int, int]]:
        """Times found and opened per note in the last ``days`` days."""
        totals: dict[str, tuple[int, int]] = {}
        for _, path, found, opened in self.daily(days):
            earlier = totals.get(path, (0, 0))
            totals[path] = (earlier[0] + found, earlier[1] + opened)
        return totals

    def opened_totals(
        self, days: int, *, as_of: date | datetime | None = None
    ) -> dict[str, int]:
        """Times each note was opened in the ``days`` days ending on ``as_of``."""
        today = self._today(as_of)
        since = (today - timedelta(days=days)).isoformat()
        sql = (
            "SELECT path, SUM(opened) FROM doc_usage "
            "WHERE day > ? AND day <= ? GROUP BY path HAVING SUM(opened) > 0"
        )
        rows = self._run((sql, [(since, today.isoformat())]))
        return {str(path): int(total) for path, total in rows}
