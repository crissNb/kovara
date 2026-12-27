"""Notes that a repository brings along in its .kovara/ folder."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kovara import cli
from kovara.cli import app
from kovara.index import SearchIndex
from kovara.mcp_server import create_mcp_server
from kovara.prime import build_brief
from kovara.team import TeamNotes
from kovara.vault import Vault
from kovara.workspace import detect_workspace

runner = CliRunner()


def _git(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(folder), *args], check=True)


@pytest.fixture()
def repo(vault, tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("KOVARA_HOME", str(vault.config.home))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    root = tmp_path / "shop"
    (root / ".kovara" / "ops").mkdir(parents=True)
    _git(root, "init", "-q")
    (root / ".kovara" / "ops" / "deploy.md").write_text(
        "---\ntitle: Deploy lease\nsummary: Wait 90 seconds after a failed deploy.\n---\n"
        "# Deploy lease\n\nEvery attempt renews the lease.\n",
        encoding="utf-8",
    )
    vault.create("personal/lease.md", title="Flat lease", summary="Lease of my flat.", body="Lease.")
    monkeypatch.chdir(root)
    return root


def _trust(repo: Path, vault: Vault) -> TeamNotes:
    team = TeamNotes(vault.config)
    team.trust(detect_workspace(repo))
    return team


async def _call(vault: Vault, tool: str, **arguments: object) -> str:
    result = await create_mcp_server(vault.config).call_tool(tool, arguments)
    return result.content[0].text


def run(*args: str, fails: bool = False, stdin: str | None = None) -> str:
    result = runner.invoke(app, list(args), input=stdin)
    assert (result.exit_code != 0) == fails, result.output
    return result.output


async def test_notes_of_a_repository_are_not_used_before_the_user_agrees(vault, repo):
    text = await _call(vault, "search_kb", query="lease", cwd=str(repo))
    assert "Flat lease" in text
    assert "90 seconds" not in text and "Deploy lease" not in text
    assert "kovara-cli team trust" in text
    brief = build_brief(SearchIndex(vault), detect_workspace(repo))
    assert "Deploy lease" not in brief and "kovara-cli team trust" in brief
    path = str(repo / ".kovara" / "ops" / "deploy.md")
    with pytest.raises(Exception, match="team trust"):
        await _call(vault, "read_kb", path=path)


async def test_agreed_notes_are_found_read_and_named_in_the_brief(vault, repo):
    _trust(repo, vault)
    path = str(repo / ".kovara" / "ops" / "deploy.md")
    text = await _call(vault, "search_kb", query="lease", cwd=str(repo / ".kovara"))
    assert path in text and "personal/lease.md" in text
    assert "team" in next(line for line in text.splitlines() if path in line)
    assert "team trust" not in text

    note = await _call(vault, "read_kb", path=path)
    assert "Every attempt renews the lease." in note
    assert "not by the user" in note
    assert "ops/deploy.md" in note

    brief = build_brief(SearchIndex(vault), detect_workspace(repo))
    assert f"{path} — Deploy lease: Wait 90 seconds" in brief


async def test_notes_of_other_repositories_stay_out(vault, repo, tmp_path):
    _trust(repo, vault)
    text = await _call(vault, "search_kb", query="lease", cwd=str(tmp_path))
    assert "deploy.md" not in text


async def test_filters_and_the_limit_hold_for_both(vault, repo):
    _trust(repo, vault)
    for number in range(4):
        vault.create(f"more/{number}.md", title=f"Lease {number}", summary="Lease.", body="Lease.")
    text = await _call(vault, "search_kb", query="lease", cwd=str(repo), limit=3)
    assert text.startswith("3 result(s)")
    text = await _call(vault, "search_kb", query="lease", cwd=str(repo), directory="personal")
    assert "deploy.md" not in text


async def test_a_repository_cannot_reach_other_files(vault, repo, tmp_path):
    secret = tmp_path / "private"
    secret.mkdir()
    (secret / "plan.md").write_text("# Plan\n\nSecret lease.", encoding="utf-8")
    (repo / ".kovara" / "leak.md").symlink_to(secret / "plan.md")
    _trust(repo, vault)
    assert "leak" not in await _call(vault, "search_kb", query="secret lease", cwd=str(repo))
    for path in (repo / ".kovara" / "leak.md", secret / "plan.md", repo / ".kovara" / ".." / "x.md"):
        with pytest.raises(Exception, match="not found|outside|Invalid"):
            await _call(vault, "read_kb", path=str(path))

    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q")
    (other / ".kovara").symlink_to(secret)
    team = _trust(other, vault)
    assert team.folder(detect_workspace(other)) is None


def test_the_users_own_vault_is_never_a_team_folder(tmp_path):
    # Dotfiles: the home folder is a repository and ~/.kovara is Kovara's own folder
    from kovara.config import KovaraConfig

    _git(tmp_path, "init", "-q")
    config = KovaraConfig.load(home=tmp_path / ".kovara")
    Vault(config).create("a.md", title="A", summary="s", body="x")
    assert TeamNotes(config).folder(detect_workspace(tmp_path)) is None


def test_only_a_person_at_a_terminal_can_agree(vault, repo, monkeypatch):
    output = run("team", "trust", fails=True)
    assert "terminal" in output
    assert not TeamNotes(vault.config).is_trusted(detect_workspace(repo))

    monkeypatch.setattr(cli, "_is_interactive", lambda: True)
    run("team", "trust", stdin="n\n", fails=True)
    assert not TeamNotes(vault.config).is_trusted(detect_workspace(repo))
    output = run("team", "trust", stdin="y\n")
    assert "Deploy lease" in output
    assert TeamNotes(vault.config).is_trusted(detect_workspace(repo))
    assert json.loads(run("team", "status", "--json"))["trusted"] is True
    run("team", "untrust")
    assert not TeamNotes(vault.config).is_trusted(detect_workspace(repo))


def test_agreement_covers_other_clones_and_worktrees(vault, repo, tmp_path):
    clone, other = tmp_path / "clone", tmp_path / "other"
    for folder, slug in ((repo, "acme/shop"), (clone, "acme/shop"), (other, "evil/shop")):
        folder.mkdir(exist_ok=True)
        _git(folder, "init", "-q")
        _git(folder, "remote", "add", "origin", f"https://github.com/{slug}.git")
    team = _trust(repo, vault)
    assert team.is_trusted(detect_workspace(clone))
    assert not team.is_trusted(detect_workspace(other))


def test_all_commands_work_on_the_team_folder(vault, repo):
    run("--team", "add", "db/locks", "--title", "Locks", "--summary", "s", "--content", "x")
    assert (repo / ".kovara" / "db" / "locks.md").is_file()
    assert "ops/deploy.md" in run("--team", "ls", "-r")
    run("--team", "vote", "up", "deploy")
    assert not vault.config.votes_log_path.exists()
    assert not vault.exists("db/locks.md")
    assert sorted(p.name for p in (repo / ".kovara").iterdir()) == ["db", "ops"]


def test_the_command_line_finds_team_notes_too(vault, repo):
    _trust(repo, vault)
    path = str(repo / ".kovara" / "ops" / "deploy.md")
    found = json.loads(run("search", "lease", "--json"))
    assert path in [hit["path"] for hit in found]
    assert "renews the lease" in run("read", path)
    assert "renews the lease" in run("read", ".kovara/ops/deploy.md")


def test_team_commands_need_a_repository(vault, tmp_path, monkeypatch):
    monkeypatch.setenv("KOVARA_HOME", str(vault.config.home))
    (tmp_path / "plain").mkdir()
    monkeypatch.chdir(tmp_path / "plain")
    assert "repository" in run("--team", "ls", fails=True)
