"""Malformed or unknown frontmatter must never be wiped, rewritten, or widened in scope."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kovara.index import SearchIndex
from kovara.lint import VaultLinter
from kovara.markdown import FrontmatterError, extract_inline_links, extract_sections, parse_markdown
from kovara.vault import Vault
from kovara.voting import VoteStore
from kovara.web.server import create_app

BROKEN = """---
title: Secret plan
scope: project
tags: [a, b
votes: {up: 4, down: 0}
---

Walrus body links to [[n/target]].
"""


def _write(vault: Vault, path: str, raw: str) -> Path:
    fs_path = vault.root / path
    fs_path.parent.mkdir(parents=True, exist_ok=True)
    fs_path.write_text(raw, encoding="utf-8")
    return fs_path


def test_web_save_with_broken_yaml_returns_400_with_position_and_keeps_file(vault: Vault):
    vault.create("n/a", title="A", body="x", tags=["keep"])
    before = (vault.root / "n/a.md").read_text()
    client = TestClient(create_app(vault.config), base_url="http://127.0.0.1:7337")
    client.get("/")
    res = client.put("/api/doc", json={"path": "n/a.md", "raw": BROKEN})
    assert res.status_code == 400
    assert "line 5" in res.json()["detail"]
    assert (vault.root / "n/a.md").read_text() == before


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("---\n- just\n- a list\n---\nbody\n", "mapping"),
        ("---\nscope: repo\n---\nbody\n", "scope"),
        ("---\npinned: maybe\n---\nbody\n", "pinned"),
        ("---\nrelations:\n  - {target: b, type: blocks}\n---\nbody\n", "blocks"),
        ("---\ntitle: never closed\n\nbody\n", "closing"),
    ],
)
def test_write_raw_rejects_frontmatter_it_cannot_represent(vault: Vault, raw: str, message: str):
    vault.create("n/a", title="A", body="x")
    before = (vault.root / "n/a.md").read_text()
    with pytest.raises(FrontmatterError, match=message):
        vault.write_raw("n/a.md", raw)
    assert (vault.root / "n/a.md").read_text() == before


def test_mutations_refuse_a_note_with_unparseable_frontmatter(vault: Vault):
    fs_path = _write(vault, "n/broken.md", BROKEN)
    vault.create("n/target", title="T", body="x")
    store = VoteStore(vault)
    for mutate in (
        lambda: vault.update("n/broken.md", summary="new"),
        lambda: vault.add_relation("n/broken.md", "n/target.md"),
        lambda: store.vote("n/broken.md", "up"),
        lambda: vault.create("n/broken", title="B", body="y", overwrite=True),
    ):
        with pytest.raises(FrontmatterError):
            mutate()
    assert fs_path.read_text() == BROKEN
    assert store.history("n/broken.md") == []


def test_move_rewrites_links_but_keeps_broken_frontmatter_verbatim(vault: Vault):
    fs_path = _write(vault, "n/broken.md", BROKEN)
    vault.create("n/target", title="T", body="x")
    vault.move("n/target.md", "z/renamed.md")
    assert fs_path.read_text() == BROKEN.replace("[[n/target]]", "[[z/renamed]]")

    vault.move("n/broken.md", "z/broken.md")
    assert "tags: [a, b\n" in (vault.root / "z/broken.md").read_text()


@pytest.mark.parametrize("scope", ["repo", "local", "Projct"])
def test_unknown_scope_is_hidden_from_other_workspaces_and_survives_votes(vault: Vault, scope: str):
    fs_path = _write(vault, "n/private.md", f"---\ntitle: P\nscope: {scope}\n---\nwalrus\n")
    index = SearchIndex(vault)
    assert index.search("walrus") == []
    VoteStore(vault, index).vote("n/private.md", "up")
    assert f"scope: {scope}\n" in fs_path.read_text()
    vault.update("n/private.md", scope="global")
    assert "scope: global\n" in fs_path.read_text()


def test_broken_yaml_still_honours_the_declared_scope(vault: Vault):
    _write(vault, "n/private.md", BROKEN)
    _write(vault, "n/public.md", BROKEN.replace("scope: project", "scope: global"))
    assert [h.path for h in SearchIndex(vault).search("walrus")] == ["n/public.md"]


def test_unknown_relation_type_survives_a_vote(vault: Vault):
    raw = "---\ntitle: R\nrelations:\n- target: n/b.md\n  type: blocks\n---\nbody\n"
    fs_path = _write(vault, "n/r.md", raw)
    VoteStore(vault).vote("n/r.md", "up")
    assert "type: blocks" in fs_path.read_text()


@pytest.mark.parametrize(
    ("value", "expected"),
    [('"false"', False), ('"true"', True), ("no", False), ("yes", True), ("0", False), ("1", True)],
)
def test_pinned_parses_common_boolean_spellings(value: str, expected: bool):
    assert parse_markdown("a.md", f"---\npinned: {value}\n---\n").pinned is expected


def test_byte_order_mark_does_not_hide_frontmatter():
    doc = parse_markdown("a.md", "\ufeff---\ntitle: With BOM\nscope: project\n---\nbody\n")
    assert (doc.title, doc.scope, doc.body) == ("With BOM", "project", "body\n")


def test_single_line_triple_backticks_do_not_swallow_the_document():
    body = "Run ```npm test``` first.\n\n```npm ci```\n\n## After\n\nSee [[n/b]].\n"
    assert extract_inline_links(body, "n/a.md") == ["n/b.md"]
    assert [s.heading for s in extract_sections(body, "T")] == ["T", "After"]


def test_non_utf8_note_is_reported_and_never_rewritten(vault: Vault):
    fs_path = vault.root / "n" / "latin.md"
    fs_path.parent.mkdir(parents=True)
    fs_path.write_bytes(b"---\ntitle: caf\xe9\n---\nbody\n")
    with pytest.raises(FrontmatterError, match="UTF-8"):
        vault.update("n/latin.md", summary="s")
    assert fs_path.read_bytes() == b"---\ntitle: caf\xe9\n---\nbody\n"
    assert "MALFORMED_FRONTMATTER" in {i.code for i in VaultLinter(vault).run()}


def test_linter_reports_malformed_frontmatter_with_position(vault: Vault):
    _write(vault, "n/broken.md", BROKEN)
    _write(vault, "n/scope.md", "---\ntitle: S\nscope: repo\n---\nbody\n")
    issues = {i.path: i for i in VaultLinter(vault).run() if i.code == "MALFORMED_FRONTMATTER"}
    assert issues["n/broken.md"].severity == "error"
    assert issues["n/broken.md"].details["line"] == 5
    assert "repo" in issues["n/scope.md"].message


def test_move_skips_unreadable_notes_instead_of_failing_halfway(vault: Vault):
    vault.create("n/a", title="A", body="x")
    vault.create("n/z", title="Z", body="See [[n/a]].")
    latin = vault.root / "n" / "latin.md"
    latin.write_bytes(b"caf\xe9 [[n/a]]\n")
    _, rewritten = vault.move("n/a.md", "m/b.md")
    assert rewritten == ["n/z.md"]
    assert latin.read_bytes() == b"caf\xe9 [[n/a]]\n"
    assert not vault.exists("n/a.md")
