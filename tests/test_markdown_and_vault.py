"""Tests for Markdown parsing, Vault hierarchy operations, move rewriting, and Graph engine."""

from __future__ import annotations

import pytest

from kovara.graph import KnowledgeGraph
from kovara.index import SearchIndex
from kovara.markdown import normalize_doc_path, parse_markdown
from kovara.models import Origin, Relation
from kovara.vault import DocExistsError, DocNotFoundError, Vault


def test_normalize_doc_path_validates_and_normalizes():
    assert normalize_doc_path("python/sqlite") == "python/sqlite.md"
    assert normalize_doc_path("python/sqlite.md") == "python/sqlite.md"
    assert normalize_doc_path("a//b/./c") == "a/b/c.md"

    with pytest.raises(ValueError):
        normalize_doc_path("../escape.md")
    with pytest.raises(ValueError):
        normalize_doc_path("/abs/path.md")
    with pytest.raises(ValueError):
        normalize_doc_path(".hidden/note.md")


def test_parse_markdown_extracts_frontmatter_and_inline_links():
    raw = """---
title: WAL Mode in SQLite
summary: Enable WAL for concurrent readers.
scope: global
tags: [sqlite, python]
relations:
  - target: databases/busy-timeout.md
    type: depends_on
    note: Pair WAL with busy_timeout
votes:
  up: 3
  down: 1
---

Always pair WAL with [[databases/fts5-indexing|FTS5]] and [locking](./locking.md).
Ignore `[[code/inline-ignored]]` and:

```markdown
[[code/fenced-ignored]]
```
"""
    doc = parse_markdown("databases/sqlite-wal.md", raw)
    assert doc.title == "WAL Mode in SQLite"
    assert doc.scope == "global"
    assert doc.tags == ["sqlite", "python"]
    assert doc.votes.up == 3
    assert doc.votes.down == 1
    assert len(doc.relations) == 1
    assert doc.relations[0].target == "databases/busy-timeout.md"
    assert doc.relations[0].type == "depends_on"
    assert doc.inline_links == ["databases/fts5-indexing.md", "databases/locking.md"]


def test_vault_organic_hierarchy_adjacent_and_move(vault: Vault):
    # Vault starts completely empty with zero hardcoded folders
    assert vault.iter_doc_paths() == []
    assert vault.ls()["directories"] == []

    vault.create(
        "engineering/sqlite/wal",
        title="SQLite WAL",
        summary="WAL notes",
        body="See [[engineering/sqlite/fts5]].",
        tags=["sqlite"],
    )
    vault.create(
        "engineering/sqlite/fts5",
        title="SQLite FTS5",
        summary="BM25 notes",
        body="Pair with [WAL](./wal.md).",
        relations=[Relation(target="engineering/sqlite/wal.md", type="related")],
    )
    vault.create(
        "engineering/overview",
        title="Engineering Overview",
        body="Top-level engineering note.",
    )
    vault.create(
        "engineering/sqlite/tuning/pragmas",
        title="SQLite Pragmas",
        body="Nested child dir note.",
    )

    with pytest.raises(DocExistsError):
        vault.create("engineering/sqlite/wal", title="Dup", body="nope")

    adj = vault.adjacent("engineering/sqlite/wal.md")
    assert [e.path for e in adj.same_dir] == ["engineering/sqlite/fts5.md"]
    assert [e.path for e in adj.parent_dir] == ["engineering/overview.md"]
    assert [e.path for e in adj.child_dirs] == ["engineering/sqlite/tuning/pragmas.md"]

    # Move fts5 and verify incoming wikilinks + relations rewrite cleanly
    moved, rewritten = vault.move("engineering/sqlite/fts5.md", "search/fts5-guide.md")
    assert moved.path == "search/fts5-guide.md"
    assert "engineering/sqlite/wal.md" in rewritten

    wal = vault.read("engineering/sqlite/wal.md")
    assert "[[search/fts5-guide]]" in wal.body
    assert "search/fts5-guide.md" in wal.inline_links

    with pytest.raises(DocNotFoundError):
        vault.read("engineering/sqlite/fts5.md")


def test_graph_relations_backlinks_and_flatten(vault: Vault):
    vault.create(
        "prefs/commits",
        title="Commit Style",
        body="Use semantic commits.",
        scope="global",
    )
    vault.create(
        "tools/git-hooks",
        title="Git Hooks",
        body="Enforces [[prefs/commits]].",
        scope="global",
        relations=[Relation(target="prefs/commits.md", type="depends_on")],
    )
    vault.create(
        "kovara/release-flow",
        title="Release Flow",
        body="Uses [[tools/git-hooks]].",
        scope="project",
        origin=Origin(repo="github.com/crissnb/kovara"),
    )

    graph = KnowledgeGraph(SearchIndex(vault))
    rels = graph.relations_for("prefs/commits.md", depth=2)
    assert len(rels.incoming) == 1
    assert rels.incoming[0].source == "tools/git-hooks.md"
    assert any(e.source == "kovara/release-flow.md" and e.hop == 2 for e in rels.extended)

    hier_graph = graph.build_graph(flatten=False)
    assert any(n.kind == "directory" for n in hier_graph.nodes)
    assert any(e.kind == "hierarchy" for e in hier_graph.edges)
    assert any(e.kind == "relation" for e in hier_graph.edges)

    flat_graph = graph.build_graph(flatten=True)
    assert all(n.kind == "doc" for n in flat_graph.nodes)
    assert all(e.kind == "relation" for e in flat_graph.edges)
