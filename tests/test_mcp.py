"""Tests for kovara-mcp server exposing strictly `search_kb` and `read_kb`."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from kovara.config import KovaraConfig
from kovara.mcp_server import create_mcp_server
from kovara.models import Relation
from kovara.vault import Vault
from kovara.workspace import build_origin_from_workspace, detect_workspace
from tests.conftest import init_git_repo


def _extract_text(result) -> str:
    """Extract text payload from MCP call_tool return value across mcp SDK versions."""
    if isinstance(result, tuple):
        content_blocks = result[0]
    elif hasattr(result, "content"):
        content_blocks = result.content
    else:
        content_blocks = result
    return "\n".join(getattr(block, "text", str(block)) for block in content_blocks)


async def test_mcp_exposes_only_search_kb_and_read_kb(kovara_config: KovaraConfig):
    server = create_mcp_server(kovara_config)
    tools = await server.list_tools()
    by_name = {t.name: t for t in tools}
    assert sorted(by_name) == ["read_kb", "search_kb"]

    # Verify structured_output=False (no wasted outputSchema) and titles set
    for tool in tools:
        assert tool.title and tool.title.startswith("Kovara:")
        assert tool.output_schema is None

    # Transparency drift guard: README.md must contain exact verbatim tool descriptions
    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    for name in ("search_kb", "read_kb"):
        desc = by_name[name].description
        assert desc and desc in readme, f"README.md is out of sync with {name} description"


async def test_mcp_read_kb_section_strips_markdown_hashes(kovara_config: KovaraConfig):
    vault = Vault(kovara_config)
    vault.create(
        "db/wal",
        title="WAL",
        body="## Setup\n\nEnable WAL.\n\n## Pitfalls\n\nWatch busy_timeout.\n",
    )
    server = create_mcp_server(kovara_config)
    res = await server.call_tool("read_kb", {"path": "db/wal", "section": "## Pitfalls"})
    text = _extract_text(res)
    assert "Watch busy_timeout." in text
    assert "Enable WAL." not in text


async def test_mcp_search_and_read_with_workspace_scoping(
    kovara_config: KovaraConfig, tmp_path: Path
):
    vault = Vault(kovara_config)
    repo_a = init_git_repo(tmp_path / "repo-a", "git@github.com:org/repo-a.git")
    repo_b = init_git_repo(tmp_path / "repo-b", "git@github.com:org/repo-b.git")

    vault.create(
        "prefs/testing",
        title="Testing Preference",
        summary="Always write pytest tests",
        scope="global",
        body="Prefer pytest with fixtures over unittest.",
    )
    vault.create(
        "repo-a/secrets",
        title="Repo A Deploy Token Flow",
        summary="OIDC workload identity",
        scope="project",
        origin=build_origin_from_workspace(detect_workspace(repo_a)),
        relations=[Relation(target="prefs/testing.md", type="related")],
        body="Repo A authenticates via GitHub OIDC token exchange.",
    )

    server = create_mcp_server(kovara_config)

    # Search inside repo_a finds repo-a/secrets
    res_a = await server.call_tool("search_kb", {"query": "OIDC deploy", "cwd": str(repo_a)})
    text_a = _extract_text(res_a)
    assert "repo-a/secrets.md" in text_a

    # Search inside repo_b hides repo-a/secrets by default
    res_b = await server.call_tool("search_kb", {"query": "OIDC deploy", "cwd": str(repo_b)})
    text_b = _extract_text(res_b)
    assert "repo-a/secrets.md" not in text_b

    # Expanding with include_all_projects finds it
    res_all = await server.call_tool(
        "search_kb",
        {"query": "OIDC deploy", "cwd": str(repo_b), "include_all_projects": True},
    )
    assert "repo-a/secrets.md" in _extract_text(res_all)

    # read_kb returns markdown + compact metadata/relations footer
    read_res = await server.call_tool("read_kb", {"path": "repo-a/secrets"})
    read_text = _extract_text(read_res)
    assert "GitHub OIDC token exchange" in read_text
    assert "kovara: path=repo-a/secrets.md" in read_text
    assert "related->prefs/testing.md" in read_text

    # Missing path returns helpful message rather than crashing
    missing_res = await server.call_tool("read_kb", {"path": "does/not/exist"})
    assert "not found" in _extract_text(missing_res).lower()


async def test_mcp_live_stdio_subprocess_handshake(kovara_config: KovaraConfig):
    vault = Vault(kovara_config)
    vault.create(
        "prefs/git",
        title="Git Preferences",
        summary="Semantic commits always",
        body="Use feat:, fix:, chore: prefixes.",
    )
    env = {**os.environ, "KOVARA_HOME": str(kovara_config.home)}
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "kovara.mcp_server"],
        env=env,
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = await session.list_tools()
        assert sorted(t.name for t in tools.tools) == ["read_kb", "search_kb"]
        search_res = await session.call_tool("search_kb", {"query": "semantic commits"})
        assert "prefs/git.md" in _extract_text(search_res)
        read_res = await session.call_tool("read_kb", {"path": "prefs/git"})
        assert "Use feat:, fix:, chore: prefixes." in _extract_text(read_res)
