"""How links and shared tags influence search results."""

from __future__ import annotations

import pytest

from evals.retrieval.corpus import DEV, TEST
from evals.retrieval.run import build_index, evaluate
from kovara.graph_rank import spread_relevance
from kovara.index import SearchIndex
from kovara.markdown import extract_sections
from kovara.mcp_server import create_mcp_server
from kovara.models import Origin, Relation, WorkspaceIdentity

APP = WorkspaceIdentity(cwd="/w/app", git_root="/w/app", repo="github.com/acme/app")


@pytest.fixture()
def index(vault) -> SearchIndex:
    return SearchIndex(vault)


def _add(vault, path: str, *links: tuple[str, str], **fields) -> None:
    relations = [Relation(type=kind, target=target) for kind, target in links]
    vault.create(
        path, **({"title": path, "body": "Details.", "relations": relations} | fields)
    )


def _spread(edges: list[tuple[str, str, float]], seeds: dict[str, float]) -> dict[str, float]:
    graph: dict[str, dict[str, float]] = {}
    for a, b, weight in edges:
        graph.setdefault(a, {})[b] = weight
        graph.setdefault(b, {})[a] = weight
    return spread_relevance(seeds, lambda nodes: {n: graph.get(n, {}) for n in nodes})


def test_relevance_fades_with_distance_and_link_weight():
    scores = _spread([("a", "b", 1.0), ("b", "c", 1.0), ("a", "d", 0.6)], {"a": 1.0})
    assert scores["b"] > scores["d"] > 0
    assert scores["b"] > scores["c"] > 0
    assert "a" not in scores or scores["a"] < 1


def test_two_matches_endorse_a_shared_neighbour():
    edges = [("a", "x", 1.0), ("b", "x", 1.0), ("a", "y", 1.0), ("b", "z", 1.0)]
    scores = _spread(edges, {"a": 1.0, "b": 1.0})
    assert scores["x"] > scores["y"]
    assert scores["x"] > scores["z"]


def test_a_note_linked_to_everything_gains_little():
    edges = [("a", "hub", 1.0), ("b", "hub", 1.0), ("a", "x", 1.0)]
    edges += [("hub", f"n{i}", 1.0) for i in range(30)]
    scores = _spread(edges, {"a": 1.0, "b": 1.0})
    assert scores["x"] > 2 * scores["hub"]
    assert max(scores.get(f"n{i}", 0) for i in range(30)) < 0.05


def test_benchmark_finds_linked_notes_without_noise(tmp_path):
    index = build_index(tmp_path)
    for queries in (DEV, TEST):
        result = evaluate(index, queries)
        assert result["linked"] >= 0.75, result
        assert result["extra"] <= 1.0, result
        assert result["index_note"] <= 1, result


def test_linked_note_names_its_source_and_keeps_the_project_boost(vault, index):
    _add(vault, "a.md", ("depends_on", "ours.md"), ("depends_on", "shared.md"), body="walrus")
    _add(vault, "ours.md", scope="project", origin=Origin(repo=APP.repo))
    _add(vault, "shared.md")
    hits = {h.path: h for h in index.search("walrus", workspace=APP)}
    assert hits["a.md"].retrieval_source == "match"
    assert hits["a.md"].linked_from is None
    assert hits["ours.md"].retrieval_source == "linked"
    assert hits["ours.md"].linked_from == "a.md"
    assert hits["ours.md"].scope_reason == "project_repo"
    assert hits["ours.md"].score > hits["shared.md"].score


@pytest.mark.parametrize("kind", ["supersedes", "contradicts"])
def test_conflicting_notes_are_not_treated_as_related(vault, index, kind):
    _add(vault, "a.md", (kind, "b.md"), body="walrus")
    _add(vault, "b.md")
    assert [h.path for h in index.search("walrus")] == ["a.md"]


def test_hidden_notes_do_not_pass_relevance_on(vault, index):
    _add(vault, "a.md", ("related", "other.md"), body="walrus")
    _add(
        vault,
        "other.md",
        ("related", "c.md"),
        scope="project",
        origin=Origin(repo="github.com/acme/other"),
    )
    _add(vault, "c.md")
    assert [h.path for h in index.search("walrus", workspace=APP)] == ["a.md"]


def test_a_rare_shared_tag_ranks_a_match_higher_but_adds_no_results(vault, index):
    for i in range(12):
        _add(vault, f"filler-{i}.md", tags=["common"])
    _add(vault, "best.md", title="Walrus", body="walrus", tags=["arctic", "common"])
    _add(vault, "b-tagged.md", body="walrus notes", tags=["arctic", "common"])
    _add(vault, "a-plain.md", body="walrus notes", tags=["common"])
    _add(vault, "silent.md", tags=["arctic"])
    paths = [h.path for h in index.search("walrus")]
    assert paths == ["best.md", "b-tagged.md", "a-plain.md"]


async def test_contradictions_are_shown_on_both_notes(vault, index):
    _add(vault, "a.md", ("contradicts", "b.md"), body="walrus")
    _add(vault, "b.md", body="walrus")
    _add(vault, "c.md", body="walrus")
    hits = {h.path: h.contradicted_by for h in index.search("walrus")}
    assert hits == {"a.md": ["b.md"], "b.md": ["a.md"], "c.md": []}

    server = create_mcp_server(vault.config)
    result = await server.call_tool("search_kb", {"query": "walrus", "cwd": str(vault.root)})
    content = result.content if hasattr(result, "content") else result[0]
    assert "contradicts:b.md" in content[0].text


def test_inline_triple_backticks_do_not_hide_the_rest_of_a_note():
    raw = "# T\n\n```inline``` text\n\n## Later\n\nbody\n"
    assert [s.heading for s in extract_sections(raw, fallback_title="x")] == ["T", "Later"]
