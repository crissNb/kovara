"""Re-entrant, cross-platform advisory lock serializing vault mutations.

``flock`` belongs to an open file description, so a second ``open()`` in the same process
would deadlock against the first. Each lock path therefore maps to one process-wide holder:
an ``RLock`` orders threads and a depth counter keeps the OS lock until the outermost exit.
"""

from __future__ import annotations

import contextlib
import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import IO

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

DEFAULT_LOCK_TIMEOUT = 30.0


class VaultLockTimeout(TimeoutError):
    """Raised when another agent holds the vault lock for longer than the timeout."""


class _LockHolder:
    __slots__ = ("depth", "handle", "rlock")

    def __init__(self) -> None:
        self.rlock = threading.RLock()
        self.depth = 0
        self.handle: IO[str] | None = None


_holders: dict[str, _LockHolder] = {}
_holders_guard = threading.Lock()


def _reset_after_fork() -> None:
    """A forked child must not believe it owns locks held by its parent's threads."""
    global _holders_guard
    _holders.clear()
    _holders_guard = threading.Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_after_fork)


def _try_os_lock(handle: IO[str]) -> bool:
    try:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
    except (BlockingIOError, PermissionError):
        return False
    return True


def _os_unlock(handle: IO[str]) -> None:
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    else:
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]


def _acquire_os_lock(lock_path: Path, deadline: float) -> IO[str]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+", encoding="utf-8")
    delay = 0.002
    try:
        while not _try_os_lock(handle):
            if time.monotonic() >= deadline:
                raise VaultLockTimeout(f"Timed out waiting for the Kovara vault lock: {lock_path}")
            time.sleep(delay)
            delay = min(delay * 2, 0.05)
    except BaseException:
        handle.close()
        raise
    return handle


@contextlib.contextmanager
def vault_file_lock(lock_path: Path, timeout: float = DEFAULT_LOCK_TIMEOUT) -> Iterator[None]:
    """Hold the exclusive vault lock; nested use in the same thread is free."""
    deadline = time.monotonic() + timeout
    key = os.path.abspath(lock_path)
    with _holders_guard:
        holder = _holders.setdefault(key, _LockHolder())

    if not holder.rlock.acquire(timeout=timeout):
        raise VaultLockTimeout(f"Timed out waiting for the Kovara vault lock: {lock_path}")
    try:
        if holder.depth == 0:
            holder.handle = _acquire_os_lock(lock_path, deadline)
        holder.depth += 1
        try:
            yield
        finally:
            holder.depth -= 1
            if holder.depth == 0 and holder.handle is not None:
                handle, holder.handle = holder.handle, None
                try:
                    _os_unlock(handle)
                finally:
                    handle.close()
    finally:
        holder.rlock.release()
