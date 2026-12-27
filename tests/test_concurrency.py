"""Lost-update, re-entrancy, and atomic-rebuild regression tests for concurrent agents."""

from __future__ import annotations

import json
import multiprocessing as mp
import subprocess
import sys
import threading
import time
from multiprocessing.synchronize import Barrier
from pathlib import Path

import pytest

from kovara.authoring import add_note, change_note
from kovara.config import KovaraConfig
from kovara.index import SearchIndex
from kovara.locking import VaultLockTimeout, vault_file_lock
from kovara.models import Relation
from kovara.vault import Vault
from kovara.voting import VoteStore


def _vote_worker(home: str, count: int) -> None:
    vault = Vault(KovaraConfig.load(home=home))
    store = VoteStore(vault)
    for i in range(count):
        store.vote("n/a.md", "up", by=f"p{mp.current_process().pid}-{i}")


def test_concurrent_votes_across_processes_lose_nothing(kovara_config: KovaraConfig):
    vault = Vault(kovara_config)
    vault.create("n/a", title="A", body="x")
    ctx = mp.get_context("spawn")
    procs = [
        ctx.Process(target=_vote_worker, args=(str(kovara_config.home), 15)) for _ in range(4)
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
        assert p.exitcode == 0

    ledger = kovara_config.votes_log_path.read_text(encoding="utf-8").splitlines()
    assert len(ledger) == 60
    assert vault.read("n/a.md").votes.up == 60


def _update_worker(home: str, start: Barrier, name: str, count: int) -> None:
    vault = Vault(KovaraConfig.load(home=home))
    index = SearchIndex(vault)
    index.sync()
    start.wait(30)
    for i in range(count):
        change_note(vault, index, "n/a.md", append=f"{name}{i}", workspace=None)
    add_note(vault, index, name, title=name, body="x", workspace=None)


def _rebuild_worker(home: str, start: Barrier, count: int) -> None:
    index = SearchIndex(Vault(KovaraConfig.load(home=home)))
    start.wait(30)
    for _ in range(count):
        index.sync(force=True)
        assert index.search("start"), "a rebuild hid a note"


def test_updates_and_forced_rebuilds_across_processes_lose_nothing(kovara_config: KovaraConfig):
    vault = Vault(kovara_config)
    vault.create("n/a", title="A", body="start")
    home, names, count = str(kovara_config.home), ("w", "x", "y"), 12
    ctx = mp.get_context("spawn")
    start = ctx.Barrier(len(names) + 1)  # otherwise the first may be done before the last starts
    procs = [ctx.Process(target=_update_worker, args=(home, start, n, count)) for n in names]
    procs.append(ctx.Process(target=_rebuild_worker, args=(home, start, count)))
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
        assert p.exitcode == 0

    written = {f"{name}{i}" for name in names for i in range(count)}
    assert written <= set(vault.read("n/a.md").body.split())
    index = SearchIndex(vault)
    assert {note.path for note in index.list_notes()} == {"n/a.md", "w.md", "x.md", "y.md"}
    for word in written:
        assert "n/a.md" in {hit.path for hit in index.search(word)}


def test_concurrent_updates_and_links_across_threads_lose_nothing(vault: Vault):
    vault.create("n/a", title="A", body="start\n")
    for i in range(12):
        vault.create(f"t/{i}", title=f"T{i}", body="x")
    errors: list[Exception] = []

    def _append(i: int) -> None:
        try:
            vault.mutate("n/a.md", lambda d: setattr(d, "body", d.body + f"line-{i}\n"))
            vault.add_relation("n/a.md", f"t/{i}.md", rel_type="related")
        except Exception as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=_append, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors
    doc = vault.read("n/a.md")
    assert {f"line-{i}" for i in range(12)} <= set(doc.body.split())
    assert {r.target for r in doc.relations} == {f"t/{i}.md" for i in range(12)}


def test_lock_is_reentrant_in_a_thread_and_exclusive_between_threads(tmp_path: Path):
    lock = tmp_path / "vault.lock"
    with vault_file_lock(lock), vault_file_lock(lock, timeout=0.2):
        outcome: list[str] = []

        def _other() -> None:
            try:
                with vault_file_lock(lock, timeout=0.2):
                    outcome.append("acquired")
            except VaultLockTimeout:
                outcome.append("timeout")

        t = threading.Thread(target=_other)
        t.start()
        t.join(5)
        assert outcome == ["timeout"]

    with vault_file_lock(lock, timeout=0.2):
        pass


def test_lock_times_out_when_another_process_holds_it(tmp_path: Path):
    lock = tmp_path / "vault.lock"
    code = (
        "import sys,time;from pathlib import Path;from kovara.locking import vault_file_lock\n"
        "with vault_file_lock(Path(sys.argv[1])):\n"
        "    print('held', flush=True); time.sleep(30)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", code, str(lock)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert proc.stdout is not None and proc.stdout.readline().strip() == "held"
        started = time.monotonic()
        with pytest.raises(VaultLockTimeout), vault_file_lock(lock, timeout=0.3):
            pass
        assert time.monotonic() - started < 5
    finally:
        proc.kill()
        proc.wait()

    # The OS releases the lock of a killed process: no stale lock file to clean up.
    with vault_file_lock(lock, timeout=2):
        pass


def test_markdown_module_imports_without_fcntl():
    code = (
        "import sys; sys.modules['fcntl'] = None\n"
        "import kovara.markdown, kovara.vault\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def test_failed_vote_ledger_append_rolls_back_frontmatter(vault: Vault):
    vault.create("n/a", title="A", body="x")
    store = VoteStore(vault)
    store.log_path.mkdir(parents=True)  # appending to a directory raises OSError
    with pytest.raises(OSError):
        store.vote("n/a.md", "up")
    assert vault.read("n/a.md").votes.up == 0


def test_move_migrates_vote_ledger_in_the_same_transaction(vault: Vault):
    vault.create("n/a", title="A", body="x", relations=[Relation(target="n/b.md")])
    store = VoteStore(vault)
    store.vote("n/a.md", "up", reason="ok")
    vault.move("n/a.md", "m/c.md")
    paths = [json.loads(line)["path"] for line in store.log_path.read_text().splitlines()]
    assert paths == ["m/c.md"]
