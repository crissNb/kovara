"""What the Web UI needs from its API to edit, review and restore notes safely."""

from __future__ import annotations

import re
import subprocess

import pytest
from fastapi.testclient import TestClient

from kovara.git_vault import VaultGit
from kovara.models import Relation
from kovara.voting import VoteStore
from kovara.web.events import vault_changes
from kovara.web.server import create_app


@pytest.fixture()
def web(vault) -> TestClient:
    client = TestClient(create_app(vault.config), base_url="http://127.0.0.1:7337")
    client.get("/")  # starts the session
    return client


def _note(web: TestClient, path: str) -> dict:
    return web.get("/api/doc", params={"path": path}).json()


def test_a_save_never_overwrites_an_edit_made_since(vault, web):
    vault.create("a.md", title="A", summary="s", body="One.")
    opened = _note(web, "a.md")
    VoteStore(vault).vote("a.md", "up", by="codex")  # no conflict: the text is the same
    first = web.put(
        "/api/doc",
        json={
            "path": "a.md",
            "raw": opened["doc"]["raw"].replace("One.", "Two."),
            "expected_hash": opened["content_hash"],
        },
    )
    assert first.status_code == 200
    assert vault.read("a.md").votes.up == 1

    late = web.put(
        "/api/doc",
        json={"path": "a.md", "raw": opened["doc"]["raw"], "expected_hash": opened["content_hash"]},
    )
    assert late.status_code == 409
    assert "changed" in late.json()["detail"]
    assert "Two." in vault.read("a.md").body
    fields = {"path": "a.md", "summary": "late", "expected_hash": opened["content_hash"]}
    assert web.put("/api/doc", json=fields).status_code == 409


def test_properties_can_be_changed_without_touching_the_text(vault, web):
    vault.create("a.md", title="A", summary="s", body="One.")
    change = {
        "path": "a.md",
        "title": "B",
        "kind": "decision",
        "status": "archived",
        "aliases": ["bee"],
        "tags": ["x"],
        "pinned": True,
        "valid_until": "2030-01-01",
    }
    assert web.put("/api/doc", json=change).status_code == 200
    doc = vault.read("a.md")
    assert (doc.title, doc.kind, doc.status, doc.aliases) == ("B", "decision", "archived", ["bee"])
    assert (doc.valid_until, doc.pinned, doc.body.strip()) == ("2030-01-01", True, "One.")
    assert web.put("/api/doc", json={"path": "a.md", "kind": "", "valid_until": ""}).status_code == 200
    assert (vault.read("a.md").kind, vault.read("a.md").valid_until) == (None, None)


def test_the_folder_the_server_runs_in_says_nothing_about_a_new_note(vault, web, monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "remote", "add", "origin", "https://github.com/a/b.git"], check=True
    )
    monkeypatch.chdir(repo)
    new = {"path": "a.md", "title": "A", "summary": "s", "body": "x"}
    assert web.post("/api/doc", json=new).status_code == 201
    assert vault.read("a.md").origin is None
    new = {"path": "b.md", "title": "B", "body": "x", "scope": "project"}
    refused = web.post("/api/doc", json=new)
    assert refused.status_code == 400 and "project" in refused.json()["detail"]
    assert web.post("/api/doc", json=new | {"applies_to": ["github.com/x/y"]}).status_code == 201
    assert vault.read("b.md").applies_to == ["github.com/x/y"]


def test_a_note_comes_with_the_reasons_to_doubt_it(vault, web):
    vault.create("old.md", title="Old", summary="s", body="x")
    vault.create(
        "new.md", title="New", summary="s", body="x",
        relations=[Relation(target="old.md", type="supersedes")],
    )
    vault.create(
        "other.md", title="Other", summary="s", body="x",
        relations=[Relation(target="new.md", type="contradicts")],
    )
    assert [(c["kind"], c["targets"]) for c in _note(web, "old.md")["concerns"]] == [
        ("superseded", ["new.md"])
    ]
    VoteStore(vault).vote("new.md", "down", reason="Wrong port", by="codex")
    concerns = {c["kind"]: c for c in _note(web, "new.md")["concerns"]}
    assert concerns["contradicts"]["targets"] == ["other.md"]
    assert "Wrong port" in concerns["disputed"]["text"]


def test_open_downvotes_can_be_resolved_and_need_a_reason(vault, web):
    vault.create("a.md", title="A", summary="s", body="x")
    vote = {"path": "a.md", "direction": "down"}
    assert web.post("/api/vote", json=vote).status_code == 400
    assert web.post("/api/vote", json=vote | {"reason": "Wrong"}).json()["disputed"]
    assert not web.post("/api/resolve", json={"path": "a.md", "reason": "Fixed"}).json()["disputed"]
    assert web.post("/api/resolve", json={"path": "a.md"}).status_code == 400


def test_notes_can_be_replaced_and_empty_folders_removed(vault, web):
    vault.create("old.md", title="Old", summary="s", body="x")
    vault.create("new.md", title="New", summary="s", body="x")
    (vault.root / "empty").mkdir()
    assert web.post("/api/doc/supersede", json={"new": "new.md", "old": "old.md"}).status_code == 200
    assert vault.read("old.md").status == "superseded"
    assert web.post("/api/prune").json() == {"removed": ["empty"]}


def test_history_shows_and_restores_earlier_versions(vault, web):
    vault.create("a.md", title="A", summary="s", body="One.")
    assert web.get("/api/info").json()["git_enabled"] is False
    assert web.get("/api/git/history", params={"path": "a.md"}).status_code == 400
    git = VaultGit(vault.config)
    git.init_repo()
    vault.update("a.md", body="Two.")
    git.commit("second")

    assert web.get("/api/info").json()["git_enabled"] is True
    versions = web.get("/api/git/history", params={"path": "a.md"}).json()
    assert len(versions) == 2 and versions[0]["subject"] == "second"
    first = {"path": "a.md", "rev": versions[1]["sha"]}
    diff = web.get("/api/git/preview", params=first).json()["diff"]
    assert "-Two." in diff and "+One." in diff
    assert web.post("/api/git/restore", json=first).json()["doc"]["body"].strip() == "One."
    assert vault.read("a.md").body.strip() == "One."
    assert web.post("/api/git/restore", json=first | {"rev": "--all"}).status_code == 400


def test_search_offers_the_same_filters_as_the_command_line(vault, web):
    vault.create("db/a.md", title="Lease a", summary="s", body="x", kind="pitfall", tags=["t"])
    vault.create("b.md", title="Lease b", summary="s", body="x")
    for params in ({"kind": "pitfall"}, {"tag": "t"}, {"directory": "db"}):
        hits = web.get("/api/search", params={"q": "lease", **params}).json()
        assert [h["path"] for h in hits] == ["db/a.md"]


def test_the_graph_shows_missing_notes(vault, web):
    vault.create("a.md", title="A", summary="s", body="See [[gone]].")
    vault.create("db/b.md", title="B", summary="s", body="See [[a]].")
    graph = web.get("/api/graph", params={"flatten": True}).json()
    assert [n["path"] for n in graph["nodes"] if n["kind"] == "missing"] == ["gone.md"]
    assert [e["broken"] for e in graph["edges"] if e["target"] == "gone.md"] == [True]
    # A note that a filter hides is not missing
    graph = web.get("/api/graph", params={"flatten": True, "directory": "db"}).json()
    assert [n["path"] for n in graph["nodes"]] == ["db/b.md"]


async def test_pages_hear_about_changes(vault):
    vault.create("a.md", title="A", summary="s", body="x")
    events = vault_changes(vault.config, seconds=0.01, heartbeat=0.05)
    assert (await anext(events)).startswith("retry:")
    assert (await anext(events)).startswith(":")  # nothing changed: only shows it is still there
    vault.create("b.md", title="B", summary="s", body="x")
    while (event := await anext(events)).startswith(":"):
        pass
    assert event == "event: change\ndata: {}\n\n"
    VoteStore(vault).vote("a.md", "up")
    while (event := await anext(events)).startswith(":"):
        pass
    assert event.startswith("event: change")
    await events.aclose()


def test_the_page_loads_nothing_from_other_servers(web):
    page = web.get("/")
    assert "https:" not in page.headers["content-security-policy"]
    assert "unsafe" not in page.headers["content-security-policy"]
    assert "https://" not in page.text
    style = re.search(r'href="(/assets/[^"]+\.css)"', page.text)[1]
    fonts = re.findall(r"url\((/assets/[^)]+\.woff2)\)", web.get(style).text)
    assert {name.split("/")[-1][:9] for name in fonts} == {"jetbrains", "schibsted"}
    assert web.get(fonts[0]).content.startswith(b"wOF2")
