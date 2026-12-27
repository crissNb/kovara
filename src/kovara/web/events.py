"""Tells open pages that notes or votes changed, as server-sent events.

Agents and editors write to the vault without this server knowing, so it looks for changes every few
seconds, but only while a page is open.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

from starlette.concurrency import run_in_threadpool

from kovara.config import KovaraConfig
from kovara.ledger import ledger_stamp
from kovara.vault import Vault


def _state(vault: Vault) -> int:
    return hash((ledger_stamp(vault.config.votes_log_path), tuple(vault.scan().items())))


async def vault_changes(
    config: KovaraConfig, *, seconds: float = 2.0, heartbeat: float = 20.0
) -> AsyncIterator[str]:
    """Events for the page; comments in between show the server when a page is gone."""
    vault = Vault(config)
    yield "retry: 3000\n\n"
    known = await run_in_threadpool(_state, vault)
    last_sent = time.monotonic()
    while True:
        await asyncio.sleep(seconds)
        state = await run_in_threadpool(_state, vault)
        if state != known:
            known, last_sent = state, time.monotonic()
            yield "event: change\ndata: {}\n\n"
        elif time.monotonic() - last_sent >= heartbeat:
            last_sent = time.monotonic()
            yield ": still here\n\n"
