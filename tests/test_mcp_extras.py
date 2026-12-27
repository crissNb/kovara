"""Resources and prompts, which cost no tool descriptions, and the server over HTTP."""

from __future__ import annotations

import stat
import sys

import pytest
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from starlette.testclient import TestClient

from kovara.mcp_http import create_http_app, mcp_token
from kovara.mcp_server import create_mcp_server
from kovara.web.server import create_app

LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
ACCEPT = {"Accept": "application/json, text/event-stream"}


@pytest.fixture(autouse=True)
def outside_any_repository(monkeypatch, tmp_path):
    for name in ("KOVARA_CWD", "CLAUDE_PROJECT_DIR", "KOVARA_MCP_WRITABLE", "KOVARA_MCP_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture()
def notes(vault):
    vault.create("prefs/style.md", title="Style", summary="Be brief.", body="Text.", pinned=True)
    vault.create("db/wal.md", title="WAL", summary="Use WAL.", body="Body of the note.")
    return vault


async def _read(vault, uri: str) -> str:
    async with Client(create_mcp_server(vault.config)) as client:
        return (await client.read_resource(uri)).contents[0].text


async def test_resources_give_an_overview_and_single_notes(notes):
    async with Client(create_mcp_server(notes.config)) as client:
        listed = {str(r.uri) for r in (await client.list_resources()).resources}
        templates = {t.uri_template for t in (await client.list_resource_templates()).resource_templates}
    assert listed == {"kovara://index/pinned", "kovara://index/tree"}
    assert templates == {"kovara://note/{+path}"}
    pinned = await _read(notes, "kovara://index/pinned")
    assert "prefs/style.md" in pinned and "Text." in pinned and "wal" not in pinned
    tree = await _read(notes, "kovara://index/tree")
    assert "db/wal.md" in tree and "Use WAL." in tree and "prefs/style.md" in tree
    assert "Body of the note." in await _read(notes, "kovara://note/db/wal.md")


@pytest.mark.parametrize("path", ["../config.toml", "%2e%2e/config.toml", "/etc/passwd", "missing"])
async def test_note_resources_stay_in_the_vault(notes, path):
    notes.config.config_path.write_text("secret", encoding="utf-8")
    async with Client(create_mcp_server(notes.config)) as client:
        with pytest.raises(MCPError):
            await client.read_resource(f"kovara://note/{path}")


async def test_note_paths_can_be_completed(notes):
    from mcp.types import ResourceTemplateReference

    ref = ResourceTemplateReference(type="ref/resource", uri="kovara://note/{+path}")
    async with Client(create_mcp_server(notes.config)) as client:
        found = await client.complete(ref, {"name": "path", "value": "wal"})
    assert found.completion.values == ["db/wal.md"]


async def test_prompts_for_the_start_the_end_and_cleaning_up(notes):
    async def text(name: str, writable: bool = False, **arguments) -> str:
        async with Client(create_mcp_server(notes.config, writable=writable)) as client:
            return (await client.get_prompt(name, arguments)).messages[0].content.text

    async with Client(create_mcp_server(notes.config)) as client:
        assert {p.name for p in (await client.list_prompts()).prompts} == {"brief", "capture", "audit"}
    assert "prefs/style.md" in await text("brief")
    assert "kovara-cli add" in await text("capture")
    assert "upsert_kb" in await text("capture", writable=True)
    notes.create("empty.md", title="Empty", body="x")
    assert "empty.md" in await text("audit")


# --- HTTP ---------------------------------------------------------------------------------------


def _http(vault, **options) -> TestClient:
    app = create_http_app(vault.config, host="127.0.0.1", port=7338, **options)
    return TestClient(app, base_url="http://127.0.0.1:7338")


def test_the_token_is_private_and_stays_the_same(vault, monkeypatch):
    token = mcp_token(vault.config)
    assert len(token) >= 32
    assert mcp_token(vault.config) == token
    file = vault.config.home / "mcp_token"
    if sys.platform != "win32":
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
    monkeypatch.setenv("KOVARA_MCP_TOKEN", "from-the-environment")
    assert mcp_token(vault.config) == "from-the-environment"


def test_http_needs_the_token_and_the_right_host(notes):
    good = {"Authorization": f"Bearer {mcp_token(notes.config)}"} | ACCEPT
    with _http(notes) as client:
        assert client.post("/mcp", json=LIST, headers=ACCEPT).status_code == 401
        wrong = ACCEPT | {"Authorization": "Bearer wrong"}
        assert client.post("/mcp", json=LIST, headers=wrong).status_code == 401
        assert client.post("/mcp", json=LIST, headers=good | {"Host": "evil.test"}).status_code == 421
        foreign = good | {"Origin": "https://evil.test"}
        assert client.post("/mcp", json=LIST, headers=foreign).status_code == 403
        answer = client.post("/mcp", json=LIST, headers=good)
        assert answer.status_code == 200
        assert {t["name"] for t in answer.json()["result"]["tools"]} == {"search_kb", "read_kb"}


def test_http_does_not_take_its_own_folder_for_the_workspace(notes, monkeypatch, tmp_path):
    from tests.conftest import init_git_repo

    init_git_repo(tmp_path, "https://github.com/acme/other.git")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    call = {"name": "search_kb", "arguments": {"query": "wal"}}
    request = LIST | {"method": "tools/call", "params": call}
    headers = {"Authorization": f"Bearer {mcp_token(notes.config)}"} | ACCEPT
    with _http(notes) as client:
        text = client.post("/mcp", json=request, headers=headers).json()["result"]["content"][0]["text"]
    assert "no workspace" in text


def test_the_web_ui_serves_mcp_too(notes):
    app = create_app(notes.config)
    headers = {"Authorization": f"Bearer {mcp_token(notes.config)}"}
    with TestClient(app, base_url="http://127.0.0.1:7337") as client:
        assert client.post("/mcp", json=LIST, headers=ACCEPT).status_code == 401
        assert client.post("/mcp", json=LIST, headers=headers | ACCEPT).status_code == 200
        # The token of the harness configuration opens nothing else
        assert client.get("/api/tree", headers=headers).status_code == 401


async def test_a_real_client_can_connect(notes):
    import asyncio
    import socket

    import httpx2
    import uvicorn

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    app = create_http_app(notes.config, host="127.0.0.1", port=port, writable=True)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        headers = {"Authorization": f"Bearer {mcp_token(notes.config)}"}
        async with httpx2.AsyncClient(headers=headers) as http:
            transport = streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http)
            async with Client(transport) as client:
                result = await client.call_tool("search_kb", {"query": "wal"})
                assert "db/wal.md" in result.content[0].text
                assert len((await client.list_tools()).tools) == 4
    finally:
        server.should_exit = True
        await task
