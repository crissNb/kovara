"""Index rebuild atomicity, stale-write protection, and empty-query regression tests."""

from __future__ import annotations

import itertools
import sqlite3
import threading
from pathlib import Path

import pytest

from kovara import search as search_module
from kovara.config import KovaraConfig
from kovara.index import SearchIndex
from kovara.models import Origin
from kovara.vault import Vault
from tests.conftest import init_git_repo


def _count(index: SearchIndex) -> int:
    with sqlite3.connect(index.db_path) as conn:
        return conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]


def test_readers_never_see_a_partial_index_during_forced_rebuild(vault: Vault):
    for i in range(40):
        vault.create(f"n/{i}", title=f"Note {i}", body="## H\n\nbody words\n" * 5)
    index = SearchIndex(vault)
    index.sync()

    seen: set[int] = set()
    stop = threading.Event()

    def _poll() -> None:
        while not stop.is_set():
            seen.add(_count(index))

    t = threading.Thread(target=_poll)
    t.start()
    try:
        for _ in range(5):
            index.sync(force=True)
    finally:
        stop.set()
        t.join()
    assert seen == {40}


def test_failed_rebuild_rolls_back_to_the_previous_index(vault: Vault, monkeypatch):
    for i in range(5):
        vault.create(f"n/{i}", title=f"Note {i}", body="words")
    index = SearchIndex(vault)
    index.sync()

    calls = itertools.count()
    original = index._upsert_doc

    def _explode(*args, **kwargs):
        if next(calls) == 2:
            raise RuntimeError("disk full")
        return original(*args, **kwargs)

    monkeypatch.setattr(index, "_upsert_doc", _explode)
    with pytest.raises(RuntimeError):
        index.sync(force=True)
    assert _count(index) == 5


def test_one_search_sees_one_state_of_the_index(vault: Vault, monkeypatch):
    """Another agent saves the note between two queries of the same search."""
    vault.create("a", title="Alpha", body="alpha text")
    index = SearchIndex(vault)
    index.sync()
    other = SearchIndex(vault)
    original = search_module._keyword_scores

    def interrupted(*args):
        vault.update("a.md", append="More.")
        other.sync()
        return original(*args)

    monkeypatch.setattr(search_module, "_keyword_scores", interrupted)
    assert [hit.path for hit in index.search("alpha")] == ["a.md"]


def test_a_new_index_can_be_opened_while_another_process_creates_it(vault: Vault):
    # SQLite does not wait here, whatever the timeout: it cannot switch to WAL during a write
    vault.config.ensure_dirs()
    other = sqlite3.connect(vault.config.db_path, isolation_level=None, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")
    release = threading.Timer(0.3, other.rollback)
    release.start()
    try:
        assert SearchIndex(vault).list_notes() == []
    finally:
        release.join()
        other.close()


def test_schema_upgrade_is_atomic(vault: Vault, monkeypatch):
    vault.create("n/a", title="A", body="words")
    index = SearchIndex(vault)
    index.sync()
    with sqlite3.connect(index.db_path) as conn:
        conn.execute("UPDATE meta SET value = '0' WHERE key = 'schema_version'")

    monkeypatch.setattr("kovara.schema.SCHEMA_STATEMENTS", ("CREATE TABLE broken (",))
    with pytest.raises(sqlite3.OperationalError):
        SearchIndex(vault)
    assert _count(index) == 1


class SlowEmbedder:
    """Runs a callback while 'computing', like another agent saving during a slow embed."""

    model_id = "fake:slow"

    def __init__(self) -> None:
        self.during = None

    def embed_query(self, text):
        return [1.0, 0.0]

    def embed_documents(self, texts):
        if self.during is not None:
            callback, self.during = self.during, None
            callback()
        return [[1.0, 0.0] for _ in texts]


def test_slow_embedding_sync_does_not_overwrite_a_newer_write(vault: Vault):
    vault.create("n/a", title="A", body="original walrus")
    embedder = SlowEmbedder()
    index = SearchIndex(vault, embedder=embedder)
    embedder.during = lambda: (
        vault.update("n/a.md", body="replacement narwhal"),
        SearchIndex(vault).sync(),
    )
    index.sync()

    with sqlite3.connect(index.db_path) as conn:
        assert "narwhal" in conn.execute("SELECT body FROM docs_fts").fetchone()[0]


def test_note_deleted_during_a_slow_sync_is_not_resurrected(vault: Vault):
    vault.create("n/a", title="A", body="walrus")
    vault.create("n/b", title="B", body="walrus")
    embedder = SlowEmbedder()
    index = SearchIndex(vault, embedder=embedder)
    embedder.during = lambda: vault.delete("n/a.md")
    index.sync()
    with sqlite3.connect(index.db_path) as conn:
        assert [r[0] for r in conn.execute("SELECT path FROM docs")] == ["n/b.md"]


def test_index_recovers_when_the_database_file_is_deleted(vault: Vault):
    vault.create("n/a", title="A", body="walrus")
    index = SearchIndex(vault)
    index.sync()
    for suffix in ("", "-wal", "-shm"):
        Path(f"{index.db_path}{suffix}").unlink(missing_ok=True)
    assert [h.path for h in index.search("walrus")] == ["n/a.md"]


@pytest.fixture(scope="module")
def filtered_index(tmp_path_factory) -> tuple[SearchIndex, Path]:
    root = tmp_path_factory.mktemp("filters")
    repo = init_git_repo(root / "r", "git@github.com:o/r.git")
    vault = Vault(KovaraConfig.load(home=root / ".kovara"))
    vault.create("g/one", title="One", body="b", tags=["x"])
    vault.create(
        "p/two", title="Two", body="b", scope="project", origin=Origin(repo="github.com/o/r")
    )
    return SearchIndex(vault), repo


@pytest.mark.parametrize("query", ["", "   ", "???"])
@pytest.mark.parametrize("directory", ["", "g"])
@pytest.mark.parametrize("tag", [None, "x"])
@pytest.mark.parametrize("scope", [None, "global", "project"])
@pytest.mark.parametrize("use_cwd", [True, False])
@pytest.mark.parametrize("all_projects", [True, False])
def test_empty_query_with_every_filter_combination(
    filtered_index, query, directory, tag, scope, use_cwd, all_projects
):
    index, repo = filtered_index
    hits = index.search(
        query,
        directory=directory,
        tag=tag,
        scope_filter=scope,
        cwd=repo if use_cwd else None,
        include_all_projects=all_projects,
    )
    expected = set()
    if query.strip() == "":
        if scope != "project":
            expected.add("g/one.md")
        if scope != "global" and not directory and not tag and (use_cwd or all_projects):
            expected.add("p/two.md")
    assert {h.path for h in hits} == expected


def test_a_late_sync_keeps_links_to_notes_it_has_not_seen(vault, monkeypatch):
    """Another agent adds the target after this sync listed the notes but before it wrote."""
    vault.create("a", title="A", body="x")
    ours, theirs = SearchIndex(vault), SearchIndex(Vault(vault.config))
    ours.sync()
    vault.update("a", body="See [[b]].")
    read = Vault.read

    def read_while_b_arrives(self, path):
        doc = read(self, path)
        if self is ours.vault and not self.exists("folder/b"):
            theirs.vault.create("folder/b", title="B", body="x")
            theirs.sync()
        return doc

    monkeypatch.setattr(Vault, "read", read_while_b_arrives)
    ours.sync()
    monkeypatch.undo()
    outgoing, _ = ours.get_indexed_edges("a")
    assert [(e.target, e.exists) for e in outgoing] == [("folder/b.md", True)]
