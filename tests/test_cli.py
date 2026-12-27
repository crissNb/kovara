"""End-to-end tests for kovara-cli commands."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from kovara.cli import app
from tests.conftest import init_git_repo

runner = CliRunner()


def test_cli_full_workflow(tmp_path: Path, monkeypatch):
    home = tmp_path / ".kovara"
    monkeypatch.setenv("KOVARA_HOME", str(home))
    repo = init_git_repo(tmp_path / "demo-repo", "git@github.com:crissNb/demo-repo.git")

    # 1. Add two docs organically (no hardcoded dirs)
    res1 = runner.invoke(
        app,
        [
            "add",
            "python/uv-guide",
            "--title",
            "Use uv for Python",
            "--summary",
            "Prefer uv sync and uv run across repos.",
            "--scope",
            "global",
            "--tag",
            "python",
            "--tag",
            "uv",
            "--content",
            "Run `uv sync` and `uv run pytest`.",
            "--cwd",
            str(repo),
            "--json",
        ],
    )
    assert res1.exit_code == 0, res1.output
    doc1 = json.loads(res1.output)
    assert doc1["path"] == "python/uv-guide.md"
    assert doc1["origin"]["repo"] == "github.com/crissnb/demo-repo"

    res2 = runner.invoke(
        app,
        [
            "ingest",
            "python/ruff-config",
            "--summary",
            "Lint with ruff check",
            "--scope",
            "project",
            "--rel",
            "depends_on:python/uv-guide:Run ruff via uv run",
            "--content",
            "Use `uv run ruff check`.",
            "--cwd",
            str(repo),
            "--json",
        ],
    )
    assert res2.exit_code == 0, res2.output

    # 2. Tree, ls, adjacent, relations
    tree_res = runner.invoke(app, ["tree", "--json"])
    assert tree_res.exit_code == 0
    assert json.loads(tree_res.output)["doc_count"] == 2

    adj_res = runner.invoke(app, ["adjacent", "python/uv-guide", "--json"])
    assert adj_res.exit_code == 0
    adj = json.loads(adj_res.output)
    assert [e["path"] for e in adj["same_dir"]] == ["python/ruff-config.md"]

    rel_res = runner.invoke(app, ["relations", "python/uv-guide", "--json"])
    assert rel_res.exit_code == 0
    rels = json.loads(rel_res.output)
    assert len(rels["incoming"]) == 1
    assert rels["incoming"][0]["source"] == "python/ruff-config.md"
    assert rels["incoming"][0]["type"] == "depends_on"

    # 3. Vote & inspect vote history
    v_res = runner.invoke(
        app,
        ["vote", "up", "python/uv-guide", "--reason", "Always accurate", "--by", "codex", "--json"],
    )
    assert v_res.exit_code == 0
    assert json.loads(v_res.output)["votes"]["up"] == 1

    # 4. Scoped search
    s_res = runner.invoke(app, ["search", "ruff", "--cwd", str(repo), "--json"])
    assert s_res.exit_code == 0
    hits = json.loads(s_res.output)
    assert hits[0]["path"] == "python/ruff-config.md"

    # 5. Move doc and verify backlink rewrite
    mv_res = runner.invoke(app, ["mv", "python/uv-guide", "tooling/uv", "--json"])
    assert mv_res.exit_code == 0
    assert json.loads(mv_res.output)["rewritten_backlinks"] == ["python/ruff-config.md"]

    # 6. Lint should report zero errors
    lint_res = runner.invoke(app, ["lint", "--strict", "--json"])
    assert lint_res.exit_code == 0
    assert not any(i["severity"] == "error" for i in json.loads(lint_res.output)["issues"])

    # 7. Graph DOT export
    dot_res = runner.invoke(app, ["graph", "--flatten", "--dot"])
    assert dot_res.exit_code == 0
    assert "digraph kovara" in dot_res.output
