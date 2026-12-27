"""Tests for Kovara FastAPI REST backend."""

from __future__ import annotations

from fastapi.testclient import TestClient

from kovara.config import KovaraConfig
from kovara.web.server import create_app


def test_web_api_crud_graph_vote_and_lint(kovara_config: KovaraConfig):
    app = create_app(kovara_config)
    client = TestClient(app, base_url="http://127.0.0.1:7337")
    client.get("/")  # loading the page starts the session

    # Initial empty state
    info = client.get("/api/info")
    assert info.status_code == 200
    assert info.json()["doc_count"] == 0

    # Create two docs via API
    r1 = client.post(
        "/api/doc",
        json={
            "path": "languages/python/typing-tips",
            "title": "Python Typing Tips",
            "summary": "Use modern PEP 604 union syntax.",
            "scope": "global",
            "tags": ["python", "typing"],
            "body": "Prefer `str | None` over `Optional[str]`.",
        },
    )
    assert r1.status_code == 201
    assert r1.json()["path"] == "languages/python/typing-tips.md"

    r2 = client.post(
        "/api/doc",
        json={
            "path": "languages/python/pydantic-v2",
            "title": "Pydantic v2 Models",
            "summary": "Fast validation in Python.",
            "scope": "global",
            "tags": ["python", "pydantic"],
            "body": "See [[languages/python/typing-tips]].",
        },
    )
    assert r2.status_code == 201

    # Add explicit link
    link_res = client.post(
        "/api/doc/link",
        json={
            "src": "languages/python/pydantic-v2.md",
            "target": "languages/python/typing-tips.md",
            "type": "depends_on",
            "note": "Uses modern annotations",
        },
    )
    assert link_res.status_code == 200
    assert len(link_res.json()["relations"]["outgoing"]) == 1

    # Read doc with adjacent + backlinks
    doc_res = client.get("/api/doc", params={"path": "languages/python/typing-tips.md"})
    assert doc_res.status_code == 200
    payload = doc_res.json()
    assert payload["doc"]["title"] == "Python Typing Tips"
    assert len(payload["adjacent"]["same_dir"]) == 1
    assert len(payload["relations"]["incoming"]) == 1

    # Vote via API
    vote_res = client.post(
        "/api/vote",
        json={
            "path": "languages/python/typing-tips.md",
            "direction": "up",
            "reason": "Clean and clear",
            "by": "human",
        },
    )
    assert vote_res.status_code == 200
    assert vote_res.json()["votes"]["up"] == 1
    assert len(vote_res.json()["votes_history"]) == 1

    # Inline raw edit
    raw_doc = doc_res.json()["doc"]["raw"] + "\nAlso use `from __future__ import annotations`.\n"
    put_res = client.put(
        "/api/doc",
        json={"path": "languages/python/typing-tips.md", "raw": raw_doc},
    )
    assert put_res.status_code == 200
    assert "__future__" in put_res.json()["body"]

    # Search
    search_res = client.get("/api/search", params={"q": "PEP 604"})
    assert search_res.status_code == 200
    assert search_res.json()[0]["path"] == "languages/python/typing-tips.md"

    # Graph flattened vs hierarchical
    g_hier = client.get("/api/graph", params={"flatten": "false"}).json()
    assert any(n["kind"] == "directory" for n in g_hier["nodes"])
    g_flat = client.get("/api/graph", params={"flatten": "true"}).json()
    assert all(n["kind"] == "doc" for n in g_flat["nodes"])

    # Lint
    lint_res = client.get("/api/lint")
    assert lint_res.status_code == 200
    assert not any(i["severity"] == "error" for i in lint_res.json())
