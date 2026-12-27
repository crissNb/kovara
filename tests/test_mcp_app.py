"""The optional MCP App: the graph of notes, shown inside the conversation (SEP-1865)."""

from __future__ import annotations

import re

import pytest
from mcp.client import Client
from mcp.client.extension import advertise
from mcp.server.apps import APP_MIME_TYPE, EXTENSION_ID

from kovara.mcp_app import MAX_NOTES
from kovara.mcp_server import create_mcp_server
from kovara.models import Origin, Relation
from tests.conftest import init_git_repo

SHOWS_APPS = advertise(EXTENSION_ID, {"mimeTypes": [APP_MIME_TYPE]})


@pytest.fixture()
def notes(vault):
    vault.create("db/wal", title="WAL", body="See [[db/locks]] and [[gone]].")
    vault.create("db/locks", title="Locks", body="x", relations=[Relation(target="ops/deploy.md")])
    vault.create("ops/deploy", title="Deploy", body="x")
    vault.create(
        "shop/port", title="Port", body="x", scope="project", origin=Origin(repo="github.com/a/shop")
    )
    return vault


async def _explore(vault, *, extensions=(SHOWS_APPS,), **arguments):
    server = create_mcp_server(vault.config, app=True)
    async with Client(server, extensions=list(extensions)) as client:
        return await client.call_tool("explore_kb", arguments)


async def test_the_app_is_only_there_on_request(notes, monkeypatch):
    async with Client(create_mcp_server(notes.config)) as client:
        assert {t.name for t in (await client.list_tools()).tools} == {"search_kb", "read_kb"}
        assert not [r for r in (await client.list_resources()).resources if r.uri.startswith("ui:")]
    monkeypatch.setenv("KOVARA_MCP_APP", "1")
    async with Client(create_mcp_server(notes.config)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert tools.keys() == {"search_kb", "read_kb", "explore_kb"}
        assert tools["explore_kb"].annotations.read_only_hint
        uri = tools["explore_kb"].meta["ui"]["resourceUri"]
        page = (await client.read_resource(uri)).contents[0]
    assert page.mime_type == APP_MIME_TYPE
    assert page.text.lstrip().lower().startswith("<!doctype html>")


async def test_the_page_needs_no_network(notes):
    """Hosts forbid it unless the server asks for exceptions, and Kovara does not."""
    async with Client(create_mcp_server(notes.config, app=True)) as client:
        page = (await client.read_resource("ui://kovara/graph")).contents[0]
    markup = re.sub(r"(<script\b[^>]*>).*?</script>", r"\1", page.text, flags=re.DOTALL)
    assert not re.findall(r"""<(?:script|link|img)[^>]+(?:src|href)=["'][^"'#]""", markup)
    assert "@import" not in page.text and "@font-face" not in page.text
    assert not (page.meta or {}).get("ui", {}).get("csp")


async def test_notes_and_links_reach_the_page(notes):
    found = await _explore(notes)
    nodes = {n["id"]: n["kind"] for n in found.structured_content["nodes"]}
    assert nodes["db/wal.md"] == "doc" and nodes["gone.md"] == "missing" and "dir:db" in nodes
    links = {
        (e["source"], e["target"], e["broken"])
        for e in found.structured_content["edges"]
        if e["kind"] == "relation"
    }
    assert links == {
        ("db/wal.md", "db/locks.md", False),
        ("db/wal.md", "gone.md", True),
        ("db/locks.md", "ops/deploy.md", False),
    }
    text = found.content[0].text
    assert "3 notes" in text and "db/locks.md" in text


async def test_clients_without_apps_get_text_only(notes):
    found = await _explore(notes, extensions=())
    assert found.structured_content is None
    assert "db/ (2)" in found.content[0].text


async def test_notes_of_other_repositories_stay_hidden(notes, tmp_path):
    hidden = await _explore(notes)
    assert "shop/port.md" not in str(hidden.structured_content) + hidden.content[0].text
    repo = tmp_path / "shop"
    init_git_repo(repo, "https://github.com/a/shop.git")
    shown = await _explore(notes, cwd=str(repo))
    assert "shop/port.md" in str(shown.structured_content)


async def test_one_folder(notes):
    found = await _explore(notes, directory="ops")
    assert [n["id"] for n in found.structured_content["nodes"] if n["kind"] == "doc"] == [
        "ops/deploy.md"
    ]
    nothing = await _explore(notes, directory="nowhere")
    assert "No notes" in nothing.content[0].text


async def test_large_vaults_show_the_most_linked_notes(vault):
    vault.create("hub", title="Hub", body="x")
    for i in range(MAX_NOTES + 5):
        body = "See [[hub]]." if i >= 10 else "x"
        vault.create(f"n/{i:04}", title=f"N{i}", body=body)
    found = await _explore(vault)
    shown = [n["id"] for n in found.structured_content["nodes"] if n["kind"] == "doc"]
    assert len(shown) == MAX_NOTES and "hub.md" in shown
    assert f"{MAX_NOTES} of {MAX_NOTES + 6} notes" in found.content[0].text


async def test_notes_without_a_folder_or_link(vault):
    vault.create("port", title="Port", body="x")
    result = await _explore(vault, extensions=())
    assert result.content[0].text == "1 notes, 0 links, 0 of them to missing notes.\nNo links yet."
