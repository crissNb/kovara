"""Work that must not grow with the size of the vault, and limits that must not be hit."""

from __future__ import annotations

import random
import sqlite3
import subprocess
from pathlib import Path

import httpx
import pytest

from evals.scale import TARGETS, measure
from kovara import embeddings, workspace
from kovara.embeddings import OllamaEmbeddingProvider, pack_vector, similarities
from kovara.graph import KnowledgeGraph
from kovara.index import SearchIndex
from kovara.lint import VaultLinter, _similar_pairs
from kovara.markdown import parse_markdown
from kovara.models import Origin, Relation
from kovara.vault import Vault
from kovara.workspace import detect_workspace, doc_matches_workspace
from tests.conftest import init_git_repo


def _add(vault: Vault, path: str, **fields) -> None:
    vault.create(path, **({"title": path, "body": "Details."} | fields))


@pytest.fixture()
def reads(monkeypatch) -> list[str]:
    """Paths of the notes that were read and parsed from disk."""
    seen: list[str] = []
    original = Vault.read

    def read(self, path):
        seen.append(path)
        return original(self, path)

    monkeypatch.setattr(Vault, "read", read)
    return seen


# --- links and graph ------------------------------------------------------------------------------


def test_relations_and_graph_come_from_the_index(vault, reads):
    _add(vault, "a.md", relations=[Relation(target="b.md", type="depends_on", note="why")])
    _add(vault, "b.md", body="See [[c]] and [[missing]].")
    _add(vault, "x/c.md")
    index = SearchIndex(vault)
    index.sync()
    graph = KnowledgeGraph(index)
    reads.clear()

    found = graph.relations_for("b.md", depth=2)
    assert [(e.source, e.type, e.note, e.source_title) for e in found.incoming] == [
        ("a.md", "depends_on", "why", "a.md")
    ]
    assert [(e.target, e.exists) for e in found.outgoing] == [("x/c.md", True), ("missing.md", False)]
    data = graph.build_graph(flatten=True)
    assert {(e.source, e.target, e.broken) for e in data.edges} == {
        ("a.md", "b.md", False),
        ("b.md", "x/c.md", False),
        ("b.md", "missing.md", True),
    }
    assert reads == []


def test_relations_follow_several_hops_once(vault):
    for name, target in (("a", "b"), ("b", "c"), ("c", "a"), ("c", "d"), ("d", "e")):
        if not vault.exists(name):
            _add(vault, name)
        vault.add_relation(name, target)
    _add(vault, "e.md")
    graph = KnowledgeGraph(SearchIndex(vault))
    assert graph.relations_for("a.md", depth=1).extended == []
    two = graph.relations_for("a.md", depth=2).extended
    assert {(e.source, e.target, e.hop) for e in two} == {("b.md", "c.md", 2), ("c.md", "d.md", 2)}
    three = graph.relations_for("a.md", depth=3).extended
    assert ("d.md", "e.md", 3) in {(e.source, e.target, e.hop) for e in three}


def test_move_only_reads_notes_that_mention_the_moved_one(vault, reads):
    for n in range(20):
        _add(vault, f"other/n{n}.md")
    _add(vault, "db/wal_mode.md")
    _add(vault, "links.md", body="See [[WAL-Mode]].")
    reads.clear()
    _, rewritten = vault.move("db/wal_mode.md", "db/journal.md")
    assert rewritten == ["links.md"]
    assert not [p for p in reads if p.startswith("other/")]


def test_search_works_with_more_links_than_sql_variables(vault, monkeypatch):
    original = sqlite3.connect

    def limited(*args, **kwargs):
        conn = original(*args, **kwargs)
        conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 40)
        return conn

    _add(vault, "hub.md", title="Lease handling", body="About leases.")
    for n in range(60):
        _add(vault, f"n{n}.md", relations=[Relation(target="hub.md", type="related")])
        _add(vault, f"old{n}.md", status="superseded")
        vault.add_relation(f"n{n}.md", f"old{n}.md", "supersedes")
    monkeypatch.setattr(sqlite3, "connect", limited)
    index = SearchIndex(vault)
    assert index.search("lease handling")[0].path == "hub.md"
    assert len(index.search("", limit=100)) == 61
    assert len(index.outdated_among([f"old{n}.md" for n in range(60)])) == 60


# --- duplicates -----------------------------------------------------------------------------------


def test_similar_notes_are_found_in_large_vaults(vault):
    for n in range(420):
        (vault.root / f"n{n}.md").parent.mkdir(parents=True, exist_ok=True)
        (vault.root / f"n{n}.md").write_text(
            f"---\ntitle: topic{n} alpha{n}\nsummary: beta{n} gamma{n}\n---\nx\n", encoding="utf-8"
        )
    _add(vault, "a.md", title="Deploy the shop to staging", summary="Wait for the lease first.")
    _add(vault, "b.md", title="Deploy shop to staging", summary="Wait for the lease first!")
    similar = [i for i in VaultLinter(vault).run() if i.code == "SIMILAR_DOCS"]
    assert [i.path for i in similar] == ["a.md"]
    assert "b.md" in similar[0].message


@pytest.mark.parametrize("threshold", [0.5, 0.65, 0.8])
def test_similar_pairs_match_a_full_comparison(threshold):
    rng = random.Random(7)
    sets = [set(rng.sample("abcdefghijkl", rng.randint(1, 9))) for _ in range(150)]
    expected = {
        (i, j)
        for j in range(len(sets))
        for i in range(j)
        if len(sets[i] & sets[j]) / len(sets[i] | sets[j]) >= threshold
    }
    assert expected
    assert set(_similar_pairs(sets, threshold)) == expected


# --- parsing and storage --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "block", ["title: A\ntags: [x, y]", "a: [x\nb: 1", "a: b: c", "\ta: 1", "a: 'x\nb: 2", "a: *x", "- a"]
)
def test_fast_yaml_loader_gives_the_same_result(block, monkeypatch):
    text = f"---\n{block}\n---\nBody\n"
    fast = parse_markdown("a.md", text)
    monkeypatch.setattr("kovara.markdown._FAST_YAML", None)
    assert parse_markdown("a.md", text) == fast


def test_index_does_not_store_text_many_times(vault):
    rng = random.Random(3)
    letters = "abcdefghijklmnopqrstuvwxyz"
    text = " ".join("".join(rng.choices(letters, k=7)) for _ in range(60_000))
    for n in range(6):
        _add(vault, f"n{n}.md", body=f"## Part\n\n{text[n * 80_000 : (n + 1) * 80_000]}")
    index = SearchIndex(vault)
    index.sync()
    marker = text[1000:1040]
    with index.connection() as conn:
        copies = 0
        for (table,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND sql NOT LIKE 'CREATE VIRTUAL%'"
        ).fetchall():
            for column in [r[1] for r in conn.execute(f"PRAGMA table_info('{table}')")]:
                copies += conn.execute(
                    f"SELECT COUNT(*) FROM \"{table}\" WHERE instr(\"{column}\", ?)", (marker,)
                ).fetchone()[0]
    assert copies == 2  # once for the note, once for its section


# --- embeddings -----------------------------------------------------------------------------------


@pytest.mark.parametrize("with_numpy", [True, False])
def test_similarities(with_numpy, monkeypatch):
    if with_numpy:
        pytest.importorskip("numpy")
    else:
        monkeypatch.setattr(embeddings, "_numpy", lambda: None)
    vectors = [pack_vector([1.0, 0.0]), pack_vector([3.0, 4.0]), pack_vector([1.0, 0.0, 0.0])]
    # A vector of another size comes from another version of the model and says nothing
    assert similarities([2.0, 0.0], vectors) == pytest.approx([1.0, 0.6, 0.0], abs=1e-6)
    assert similarities([1.0], []) == []


def test_ollama_is_not_asked_again_right_after_it_was_unreachable(monkeypatch):
    now = [1000.0]
    calls: list[str] = []

    def refuse(self, url, **_):
        calls.append(url)
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx.Client, "post", refuse)
    monkeypatch.setattr(embeddings.time, "monotonic", lambda: now[0])
    provider = OllamaEmbeddingProvider("http://localhost:11434", "nomic-embed-text")
    assert provider.embed_query("a") is None
    assert provider.embed_documents(["a"]) is None
    assert len(calls) == 1
    now[0] += 61
    provider.embed_query("a")
    assert len(calls) == 2


# --- workspace ------------------------------------------------------------------------------------


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def test_workspace_is_detected_once_until_something_changes(tmp_path, monkeypatch):
    repo = init_git_repo(tmp_path / "repo")
    calls: list[list[str]] = []
    original = workspace._run_git

    def count(args, cwd):
        calls.append(args)
        return original(args, cwd)

    monkeypatch.setattr(workspace, "_run_git", count)
    first = detect_workspace(repo)
    assert calls
    calls.clear()
    assert detect_workspace(repo) == first
    assert calls == []

    _git(repo, "remote", "add", "origin", "https://github.com/acme/shop.git")
    assert detect_workspace(repo).repo == "github.com/acme/shop"
    (repo / "package.json").write_text("{}", encoding="utf-8")
    assert "javascript" in detect_workspace(repo).stack_hints


def test_folder_that_becomes_a_repository_is_noticed(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    assert detect_workspace(folder).git_root is None
    init_git_repo(folder)
    assert detect_workspace(folder).root_commit


def test_worktrees_notice_a_new_remote(tmp_path):
    repo = init_git_repo(tmp_path / "repo")
    _git(repo, "worktree", "add", "-q", str(tmp_path / "tree"))
    assert detect_workspace(tmp_path / "tree").repo is None
    _git(repo, "remote", "add", "origin", "https://github.com/acme/shop.git")
    assert detect_workspace(tmp_path / "tree").repo == "github.com/acme/shop"


def test_shallow_clones_have_no_known_root_commit(tmp_path):
    repo = init_git_repo(tmp_path / "repo")
    _git(repo, "commit", "--allow-empty", "-m", "second")
    _git(tmp_path, "clone", "-q", "--depth", "1", f"file://{repo}", "shallow")
    assert detect_workspace(repo).root_commit
    assert detect_workspace(tmp_path / "shallow").root_commit is None


def test_another_repository_at_the_same_path_is_another_project(vault, tmp_path):
    repo = init_git_repo(tmp_path / "repo")
    ws = detect_workspace(repo)
    origin = Origin(path=str(repo), root_commit="0123456789ab")
    _add(vault, "a.md", scope="project", origin=origin)
    assert doc_matches_workspace(vault.read("a.md"), ws) == (False, "other_project")
    vault.update("a.md", origin=Origin(path=str(repo), root_commit=ws.root_commit))
    assert doc_matches_workspace(vault.read("a.md"), ws)[0]


def test_the_scale_benchmark_runs(tmp_path):
    found = measure(tmp_path, 40)
    assert found.keys() == TARGETS.keys()
    assert all(0 < median <= p95 for median, p95 in found.values())
