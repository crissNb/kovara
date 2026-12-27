"""Finding the note that a short link such as [[sqlite-locking]] refers to."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable


def note_name(path: str) -> str:
    """File name without folder and extension; case and '-' versus '_' make no difference."""
    return path.rsplit("/", 1)[-1].removesuffix(".md").lower().replace("_", "-")


class NoteNames:
    """All notes of a vault by file name."""

    def __init__(self, paths: Iterable[str] = ()) -> None:
        self._paths = frozenset(paths)
        self._by_name: dict[str, list[str]] = defaultdict(list)
        for path in sorted(self._paths):
            self._by_name[note_name(path)].append(path)

    def matches(self, name: str) -> list[str]:
        return self._by_name.get(note_name(name), [])

    def ambiguous(self, target: str) -> list[str]:
        """The candidates if a link without a folder fits several notes."""
        if target in self._paths or "/" in target:
            return []
        matches = self.matches(target)
        return matches if len(matches) > 1 else []

    def resolve(self, target: str) -> str:
        """The note a link points at; unknown and ambiguous targets are returned unchanged."""
        if target in self._paths or "/" in target:
            return target
        matches = self.matches(target)
        return matches[0] if len(matches) == 1 else target
