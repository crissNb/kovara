"""What votes say about a note: recent ones count more, and an answered complaint is settled."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from typer.testing import CliRunner

from kovara.cli import app
from kovara.index import SearchIndex
from kovara.lint import VaultLinter
from kovara.vault import Vault
from kovara.voting import VoteStore

runner = CliRunner()


def _days_ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture()
def note(vault: Vault) -> Vault:
    vault.create("a.md", title="Lease", body="The lease lasts 90 seconds.")
    return vault


def _state(vault: Vault, path: str = "a.md") -> str:
    """The state in search results, which must be the same everywhere else."""
    index = SearchIndex(vault)
    hit = next(h for h in index.search("", limit=100) if h.path == path)
    state = "needs review" if hit.needs_review else "disputed" if hit.disputed else ""
    codes = {i.code for i in VaultLinter(vault).run() if i.path == path}
    lint = "needs review" if "NEEDS_REVIEW" in codes else "disputed" if "DISPUTED" in codes else ""
    assert lint == state
    listed = {d.path: d.votes.needs_review for d in index.list_notes()}
    assert listed[path] == (state == "needs review")
    return state


def _age_ledger(vault: Vault, days: float) -> None:
    """Pretend that all votes so far happened ``days`` earlier."""
    log = vault.config.votes_log_path
    events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    for event in events:
        moment = datetime.fromisoformat(event["timestamp"]) - timedelta(days=days)
        event["timestamp"] = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    log.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")


# --- open downvotes -------------------------------------------------------------------------------


def test_old_upvotes_do_not_hide_a_new_downvote(note):
    votes = VoteStore(note)
    for name in ("codex", "cursor", "opencode"):
        votes.vote("a.md", "up", by=name)
    assert _state(note) == ""
    votes.vote("a.md", "down", reason="It is 60 seconds now", by="claude-code")
    assert _state(note) == "disputed"
    votes.vote("a.md", "down", reason="60 seconds, see config", by="codex")
    assert _state(note) == "needs review"


def test_a_later_upvote_answers_one_downvote(note):
    votes = VoteStore(note)
    votes.vote("a.md", "down", reason="wrong", by="codex")
    votes.vote("a.md", "down", reason="wrong", by="cursor")
    votes.vote("a.md", "up", by="claude-code")
    assert _state(note) == "disputed"
    votes.vote("a.md", "up", by="opencode")
    assert _state(note) == ""


def test_an_edit_softens_older_downvotes_and_resolve_settles_them(note):
    votes = VoteStore(note)
    votes.vote("a.md", "down", reason="It is 60 seconds", by="codex")
    votes.vote("a.md", "down", reason="It is 60 seconds", by="cursor")
    note.update("a.md", tags=["x"])
    assert _state(note) == "needs review"  # the text still says the same
    note.update("a.md", body="The lease lasts 60 seconds.")
    assert _state(note) == "disputed"
    doc, event = votes.resolve("a.md", reason="Corrected the time", by="claude-code")
    assert _state(note) == ""
    assert (event.direction, event.reason) == ("resolve", "Corrected the time")
    assert "resolved: 2" in doc.raw and doc.verified_by == "claude-code"
    # The complaints stay in the history, and a new one opens the case again
    assert [e.direction for e in votes.history("a.md")] == ["resolve", "down", "down"]
    votes.vote("a.md", "down", reason="Now 45", by="codex")
    assert _state(note) == "disputed"


def test_settled_notes_stay_settled_without_the_ledger(note):
    """The ledger is not part of the vault, so another computer only has the counts."""
    votes = VoteStore(note)
    votes.vote("a.md", "down", reason="wrong", by="codex")
    note.config.votes_log_path.unlink()
    assert _state(note) == "disputed"
    votes.resolve("a.md")
    note.config.votes_log_path.unlink()
    assert _state(note) == ""


def test_votes_from_another_computer_count_too(note):
    raw = note.read("a.md").raw.replace("  down: 0", "  down: 2")
    (note.root / "a.md").write_text(raw, encoding="utf-8")
    assert _state(note) == "needs review"
    VoteStore(note).vote("a.md", "up", by="codex")
    assert _state(note) == "disputed"


def test_nothing_to_resolve(note):
    before = note.read("a.md").raw
    with pytest.raises(ValueError, match="no open downvotes"):
        VoteStore(note).resolve("a.md")
    assert note.read("a.md").raw == before


# --- repeated votes -------------------------------------------------------------------------------


def test_repeated_votes_of_one_voter_count_once(note):
    votes = VoteStore(note)
    for _ in range(3):
        doc, event = votes.vote("a.md", "up", by="codex")
    assert (doc.votes.up, event.repeated, len(votes.history("a.md"))) == (1, True, 1)
    # Another reason is worth keeping, but it is still the same voter on the same text
    votes.vote("a.md", "down", reason="It is 60 seconds", by="codex")
    votes.vote("a.md", "down", reason="The file is lease.toml", by="codex")
    votes.vote("a.md", "down", reason="It is 60 seconds", by="codex")
    assert [e.reason for e in votes.history("a.md") if e.direction == "down"] == [
        "The file is lease.toml",
        "It is 60 seconds",
    ]
    assert _state(note) == "disputed"


def test_a_vote_on_changed_text_or_on_another_day_is_new(note):
    votes = VoteStore(note)
    votes.vote("a.md", "up", by="codex")
    note.update("a.md", body="Other text")
    assert votes.vote("a.md", "up", by="codex")[0].votes.up == 2
    _age_ledger(note, 2)
    assert votes.vote("a.md", "up", by="codex")[0].votes.up == 3


# --- ranking --------------------------------------------------------------------------------------


def _multiplier(vault: Vault, path: str = "a.md") -> float:
    index = SearchIndex(vault)
    return next(d for d in index.list_notes() if d.path == path).votes.quality_multiplier


def test_votes_lose_weight_over_time(note):
    votes = VoteStore(note)
    for name in ("codex", "cursor", "opencode"):
        votes.vote("a.md", "up", by=name)
    fresh = _multiplier(note)
    _age_ledger(note, 180)
    older = _multiplier(note)
    _age_ledger(note, 5000)
    assert fresh > older > _multiplier(note) == pytest.approx(1.0, abs=0.001)


def test_weight_keeps_falling_without_any_change(note, monkeypatch):
    VoteStore(note).vote("a.md", "up", by="codex")
    now = _multiplier(note)
    later = datetime.now(UTC) + timedelta(days=360)
    monkeypatch.setattr("kovara.vote_state.now", lambda: later)
    assert 1.0 < _multiplier(note) < now


def test_resolved_downvotes_do_not_lower_the_rank(note):
    votes = VoteStore(note)
    votes.vote("a.md", "down", reason="wrong", by="codex")
    assert _multiplier(note) < 1.0
    votes.resolve("a.md")
    assert _multiplier(note) == 1.0


# --- identity -------------------------------------------------------------------------------------


def test_votes_follow_a_note_renamed_outside_kovara(note):
    votes = VoteStore(note)
    votes.vote("a.md", "down", reason="wrong", by="codex")
    (note.root / "a.md").rename(note.root / "b.md")
    note.create("a.md", title="Another note", body="Unrelated.")
    assert _state(note, "b.md") == "disputed"
    assert _state(note, "a.md") == ""
    assert [e.reason for e in votes.history("b.md")] == ["wrong"]
    assert votes.history("a.md") == []


def test_lint_reports_counts_that_differ_from_the_ledger(note):
    votes = VoteStore(note)
    votes.vote("a.md", "up", by="codex")
    codes = [i.code for i in VaultLinter(note).run()]
    assert "VOTE_LEDGER_DRIFT" not in codes
    raw = note.read("a.md").raw.replace("  up: 1", "  up: 9")
    (note.root / "a.md").write_text(raw, encoding="utf-8")
    drift = [i for i in VaultLinter(note).run() if i.code == "VOTE_LEDGER_DRIFT"]
    assert drift[0].details == {"note": {"up": 9, "down": 0}, "ledger": {"up": 1, "down": 0}}


# --- command line ---------------------------------------------------------------------------------


def _run(*args: str, code: int = 0):
    result = runner.invoke(app, list(args))
    assert result.exit_code == code, result.output
    return result


def test_resolve_command_and_hint(note, monkeypatch):
    monkeypatch.setenv("KOVARA_HOME", str(note.config.home))
    _run("vote", "down", "a", "--reason", "It is 60 seconds", "--by", "codex")
    assert "'It is 60 seconds'" in _run("read", "a").stderr
    assert "Already counted" in _run(
        "vote", "down", "a", "--reason", "It is 60 seconds", "--by", "codex"
    ).stdout
    hint = _run("update", "a", "--find", "90", "--replace", "60").stderr
    assert "kovara-cli resolve a.md" in hint
    settled = json.loads(_run("resolve", "a", "--reason", "Corrected", "--json").stdout)
    assert settled["votes"] == {"up": 0, "down": 1, "resolved": 1}
    assert "Disputed" not in _run("read", "a").stderr
    assert "resolved" in _run("votes", "a").stdout
    assert "no open downvotes" in _run("resolve", "a", code=1).stderr


def test_listings_show_the_same_state(note, monkeypatch):
    monkeypatch.setenv("KOVARA_HOME", str(note.config.home))
    for name in ("x", "y", "z"):
        _run("vote", "up", "a", "--by", name)
    for name in ("x", "y"):
        _run("vote", "down", "a", "--reason", "wrong", "--by", name)
    assert json.loads(_run("ls", "--json").stdout)["docs"][0]["needs_review"]
    assert json.loads(_run("ls", "--recursive", "--json").stdout)["docs"][0]["needs_review"]
    assert json.loads(_run("tree", "--json").stdout)["children"][0]["needs_review"]


def test_reasons_with_unusual_line_separators_are_kept(note):
    votes = VoteStore(note)
    votes.vote("a", "down", reason="wrong\u2028since\x85May", by="codex")
    assert [e.reason for e in votes.history("a")] == ["wrong\u2028since\x85May"]
    note.move("a", "b")
    assert [e.reason for e in votes.history("b")] == ["wrong\u2028since\x85May"]
