"""Counts of how often notes are found and opened. They stay on this computer."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import pytest
from typer.testing import CliRunner

from kovara.cli import app
from kovara.config import KovaraConfig
from kovara.index import SearchIndex
from kovara.lint import VaultLinter
from kovara.mcp_server import create_mcp_server
from kovara.usage import UsageLog
from kovara.vault import Vault
from kovara.voting import VoteStore

runner = CliRunner()


def _codes(vault: Vault, path: str = "a.md") -> set[str]:
    return {i.code for i in VaultLinter(vault).run() if i.path == path}


def _found(vault: Vault, times: int, path: str = "a.md") -> None:
    usage = UsageLog(vault.config)
    for _ in range(times):
        usage.record("found", [path])


def _set_day(vault: Vault, day: date) -> None:
    with sqlite3.connect(vault.config.db_path) as conn:
        conn.execute("UPDATE doc_usage SET day = ?", (day.isoformat(),))


@pytest.fixture()
def note(vault: Vault) -> Vault:
    vault.create("a.md", title="Lease", summary="About leases.", body="Text about leases.")
    raw = vault.read("a.md").raw.replace(date.today().isoformat(), "2026-01-01")
    (vault.root / "a.md").write_text(raw, encoding="utf-8")
    SearchIndex(vault).sync()
    return vault


async def test_searching_and_reading_are_counted(note, monkeypatch):
    usage = UsageLog(note.config)
    monkeypatch.setenv("KOVARA_HOME", str(note.config.home))
    assert runner.invoke(app, ["search", "leases"]).exit_code == 0
    assert runner.invoke(app, ["read", "a"]).exit_code == 0
    server = create_mcp_server(note.config)
    for tool, arguments in (
        ("search_kb", {"query": "leases"}),
        ("search_kb", {"query": "leases"}),
        ("read_kb", {"path": "a.md"}),
    ):
        await server.call_tool(tool, arguments)
    assert usage.totals(days=90) == {"a.md": (3, 2)}
    # Kovara's own look-ups do not count
    SearchIndex(note).find_neighbours(title="Lease")
    assert usage.totals(days=90) == {"a.md": (3, 2)}
    assert "votes" in note.read("a.md").raw and "found" not in note.read("a.md").raw


def test_notes_that_are_found_but_never_opened_are_reported(note):
    _found(note, 9)
    assert "LOW_UTILITY_NOISE" not in _codes(note)
    _found(note, 1)
    assert "LOW_UTILITY_NOISE" in _codes(note)
    UsageLog(note.config).record("opened", ["a.md"])
    assert "LOW_UTILITY_NOISE" not in _codes(note)


@pytest.mark.parametrize("reason", ["upvote", "pinned", "edited", "long ago"])
def test_notes_with_a_reason_to_stay_are_not_reported(note, reason):
    _found(note, 20)
    if reason == "upvote":
        VoteStore(note).vote("a.md", "up")
    elif reason == "pinned":
        note.update("a.md", pinned=True)
    elif reason == "edited":
        _set_day(note, date.today() - timedelta(days=1))
        note.update("a.md", summary="A better summary.")
    else:
        _set_day(note, date.today() - timedelta(days=100))
    assert "LOW_UTILITY_NOISE" not in _codes(note)


def test_counts_survive_a_new_index(note):
    _found(note, 3)
    SearchIndex(note).sync(force=True)
    with sqlite3.connect(note.config.db_path) as conn:
        conn.execute("UPDATE meta SET value = 'older' WHERE key = 'schema_version'")
    SearchIndex(note).sync()
    assert UsageLog(note.config).totals(days=90) == {"a.md": (3, 0)}


def test_counts_follow_a_moved_note(note, monkeypatch):
    monkeypatch.setenv("KOVARA_HOME", str(note.config.home))
    _found(note, 3)
    assert runner.invoke(app, ["mv", "a", "b/c"]).exit_code == 0
    assert UsageLog(note.config).totals(days=90) == {"b/c.md": (3, 0)}


def test_old_counts_are_deleted(note):
    _found(note, 1)
    _set_day(note, date.today() - timedelta(days=500))
    _found(note, 1)
    with sqlite3.connect(note.config.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM doc_usage").fetchone()[0] == 1


def test_counting_can_be_turned_off(note):
    note.config.config_path.write_text("[usage]\ntrack = false\n", encoding="utf-8")
    config = KovaraConfig.load(home=note.config.home)
    UsageLog(config).record("found", ["a.md"])
    assert UsageLog(config).totals(days=90) == {}


def test_counting_never_gets_in_the_way(note):
    """Another process may be writing, or a sandbox may forbid it."""
    writer = sqlite3.connect(note.config.db_path, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    UsageLog(note.config).record("found", ["a.md"])
    writer.execute("ROLLBACK")
    writer.close()
    assert UsageLog(note.config).totals(days=90) == {}


def test_long_notes_are_reported(vault):
    vault.create("long.md", title="Long", summary="s", body="line\n" * 201)
    vault.create("ok.md", title="Ok", summary="s", body="line\n" * 200)
    assert "VERBOSE_NOTE" in _codes(vault, "long.md")
    assert "VERBOSE_NOTE" not in _codes(vault, "ok.md")
