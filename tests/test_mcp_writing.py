"""Saving and rating notes over MCP, for agents that cannot run kovara-cli."""

from __future__ import annotations

import json
import os
import sys
from types import SimpleNamespace

import pytest
from mcp import Client, StdioServerParameters
from mcp.types import Implementation

from kovara.mcp_server import create_mcp_server
from kovara.vault import Vault
from tests.conftest import init_git_repo


@pytest.fixture(autouse=True)
def outside_any_repository(monkeypatch, tmp_path):
    monkeypatch.delenv("KOVARA_CWD", raising=False)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.delenv("KOVARA_MCP_WRITABLE", raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture()
def repo(tmp_path):
    folder = tmp_path / "shop"
    folder.mkdir()
    init_git_repo(folder, "https://github.com/acme/shop.git")
    (folder / "lease.js").write_text("wait(90)\n", encoding="utf-8")
    return folder


@pytest.fixture()
def call(vault):
    """Call a tool as the client "claude-ai" and return its text and whether it failed."""

    async def _call(tool: str, **arguments) -> SimpleNamespace:
        server = create_mcp_server(vault.config, writable=True)
        info = Implementation(name="claude-ai", version="1.0")
        async with Client(server, client_info=info) as client:
            result = await client.call_tool(tool, arguments)
        return SimpleNamespace(text=result.content[0].text, failed=result.is_error)

    return _call


async def test_writing_must_be_turned_on(vault, monkeypatch):
    async def names() -> set[str]:
        return {t.name for t in await create_mcp_server(vault.config).list_tools()}

    assert await names() == {"search_kb", "read_kb"}
    monkeypatch.setenv("KOVARA_MCP_WRITABLE", "1")
    assert await names() == {"search_kb", "read_kb", "upsert_kb", "vote_kb"}


async def test_the_write_tools_are_small_and_declared_as_writing(vault):
    server = create_mcp_server(vault.config, writable=True)
    tools = {t.name: t for t in await server.list_tools()}
    for name in ("upsert_kb", "vote_kb"):
        assert tools[name].annotations.read_only_hint is False
        assert tools[name].annotations.open_world_hint is False
    assert tools["upsert_kb"].annotations.destructive_hint is True
    assert tools["vote_kb"].annotations.destructive_hint is False
    size = sum(len(json.dumps(t.model_dump(exclude_none=True))) for t in tools.values())
    reading = sum(
        len(json.dumps(t.model_dump(exclude_none=True)))
        for t in tools.values()
        if t.name in ("search_kb", "read_kb")
    )
    assert size - reading < 5000  # about 1,200 tokens
    assert "vote_kb" in server.instructions
    assert "kovara-cli" not in server.instructions
    assert "kovara-cli vote" in create_mcp_server(vault.config).instructions


async def test_a_project_note_records_where_it_was_learned(vault, call, repo):
    result = await call(
        "upsert_kb",
        path="shop/lease",
        title="Lease retry",
        summary="Wait 90 seconds.",
        content="Each attempt renews the lease.",
        kind="pitfall",
        scope="project",
        tags=["deploy"],
        code_refs=["lease.js"],
        cwd=str(repo),
    )
    assert not result.failed
    assert "shop/lease.md" in result.text
    assert "github.com/acme/shop" in result.text
    doc = vault.read("shop/lease.md")
    assert (doc.scope, doc.kind, doc.tags) == ("project", "pitfall", ["deploy"])
    assert doc.applies_to == ["github.com/acme/shop"]
    assert [ref.path for ref in doc.code_refs] == ["lease.js"]
    assert doc.author == "claude-ai"
    assert "lease" in (await call("search_kb", query="lease retry", cwd=str(repo))).text


async def test_a_new_note_never_replaces_an_existing_one(vault, call):
    vault.create("a.md", title="A", body="Old text.")
    result = await call("upsert_kb", path="a", title="A", summary="s", content="New text.")
    assert result.failed
    assert "append" in result.text
    assert vault.read("a.md").body.strip() == "Old text."


async def test_notes_that_say_the_same_are_named(vault, call):
    vault.create("db/wal.md", title="SQLite WAL mode", summary="Use WAL mode.", body="x")
    result = await call(
        "upsert_kb", path="sqlite/wal-mode", title="SQLite WAL mode", summary="Use WAL mode.", content="x"
    )
    assert not result.failed
    assert "db/wal.md" in result.text


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"mode": "append", "content": "More."}, "# A\n\nOne.\n\n## B\n\nTwo.\n\nMore.\n"),
        (
            {"mode": "append", "section": "B", "content": "More."},
            "# A\n\nOne.\n\n## B\n\nTwo.\n\nMore.\n",
        ),
        ({"mode": "replace", "section": "B", "content": "Three."}, "# A\n\nOne.\n\n## B\n\nThree.\n"),
        ({"mode": "replace", "find": "One", "content": "Four"}, "# A\n\nFour.\n\n## B\n\nTwo.\n"),
    ],
)
async def test_existing_notes_are_changed_in_part(vault, call, arguments, expected):
    vault.create("a.md", title="A", body="# A\n\nOne.\n\n## B\n\nTwo.\n", tags=["x"], by="codex")
    result = await call("upsert_kb", path="a.md", tags=["y"], **arguments)
    assert not result.failed, result.text
    doc = vault.read("a.md")
    assert doc.body.strip() == expected.strip()
    assert doc.tags == ["x", "y"]
    assert doc.author == "codex"


async def test_only_the_metadata_can_change(vault, call):
    vault.create("a.md", title="A", body="Text.")
    assert not (await call("upsert_kb", path="a", mode="replace", summary="Better.")).failed
    doc = vault.read("a.md")
    assert (doc.summary, doc.body.strip()) == ("Better.", "Text.")


async def test_replacing_needs_to_know_what(vault, call):
    vault.create("a.md", title="A", body="Text.")
    result = await call("upsert_kb", path="a", mode="replace", content="All new.")
    assert result.failed
    assert "section" in result.text
    assert vault.read("a.md").body.strip() == "Text."


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"path": "../outside", "content": "x", "summary": "s"}, "outside"),
        ({"path": "a", "content": "", "summary": "s"}, "content"),
        ({"path": "a", "content": "x"}, "summary"),
        ({"path": "a", "content": "x", "summary": "s", "scope": "project"}, "cwd"),
        ({"path": "a", "content": "x", "summary": "s", "code_refs": ["b.py"]}, "cwd"),
        ({"path": "a", "content": "key " + "AKIA" + "Q3EGR2WZ7XKLM4TN", "summary": "s"}, "secret"),
        ({"path": "missing", "mode": "append", "content": "x"}, "not found"),
    ],
)
async def test_bad_requests_change_nothing(vault, call, arguments, message):
    result = await call("upsert_kb", **arguments)
    assert result.failed
    assert message.lower() in result.text.lower()
    assert not vault.list_docs()


async def test_notes_can_be_rated_and_settled(vault, call):
    vault.create("a.md", title="A", body="Port 3000.")
    assert (await call("vote_kb", path="a", direction="down", reason="")).failed
    assert not (await call("vote_kb", path="a", direction="down", reason="It is 4310")).failed
    fixed = await call("upsert_kb", path="a", mode="replace", find="3000", content="4310")
    assert "It is 4310" in fixed.text
    assert "resolve" in fixed.text
    assert not (await call("vote_kb", path="a", direction="resolve", reason="Corrected")).failed
    votes = vault.read("a.md").votes
    assert (votes.up, votes.down) == (0, 1)
    assert votes.resolved
    log = vault.config.votes_log_path.read_text(encoding="utf-8")
    assert log.count('"claude-ai"') == 2


async def test_it_can_be_turned_on_from_the_command_line(vault):
    env = {**os.environ, "KOVARA_HOME": str(vault.config.home)}
    server = StdioServerParameters(
        command=sys.executable, args=["-m", "kovara.mcp_server", "--writable"], env=env
    )
    async with Client(server) as client:
        tools = await client.list_tools()
        assert "upsert_kb" in {t.name for t in tools.tools}
    assert isinstance(vault, Vault)
