"""Models that run on this computer through the optional ``fastembed`` package."""

from __future__ import annotations

import contextlib
import sys
import threading
from collections.abc import Callable
from typing import Any


class LocalModel:
    """A model that is loaded, and the first time downloaded, when it is first needed.

    Searches also work without it, so a failure is reported once and not raised.
    """

    def __init__(self, purpose: str, load: Callable[[], Any]) -> None:
        self.purpose = purpose
        self._load = load
        self._model: Any = None
        self._failed = False
        self._lock = threading.Lock()

    def run(self, use: Callable[[Any], list]) -> list | None:
        """What ``use`` returns for the model, or None if the model does not work."""
        # MCP tools run in threads. Stdout belongs to JSON output, so download messages go to stderr
        try:
            with self._lock, contextlib.redirect_stdout(sys.stderr):
                if self._model is None and not self._failed:
                    self._model = self._load()
            return None if self._model is None else use(self._model)
        except ImportError:
            self._report("fastembed is missing, install Kovara with its `embeddings` extra")
        except Exception as exc:  # noqa: BLE001 - fastembed, onnxruntime and the download each have their own
            self._report(str(exc))
        return None

    def _report(self, problem: str) -> None:
        if not self._failed:
            print(f"Kovara searches without the {self.purpose}: {problem}", file=sys.stderr)
        self._failed = True
