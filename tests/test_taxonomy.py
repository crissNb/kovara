"""Kinds of notes, other names, references to code, and who wrote or checked a note."""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kovara.agents import current_agent
from kovara.cli import app
from kovara.code_refs import stale_code_refs
from kovara.index import SearchIndex
from kovara.lifecycle import days_overdue
from kovara.lint import VaultLinter
from kovara.markdown import edit_hash, parse_markdown, serialize_markdown
from kovara.models import KnowledgeDoc, Votes
from kovara.vault import Vault
from kovara.workspace import detect_workspace
from tests.conftest import init_git_repo

runner = CliRunner()


def _days_ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- frontmatter ----------------------------------------------------------------------------------

FULL = """---
title: Token refresh
id: 01JGFJJZ00000000000000000A
summary: How tokens are refreshed.
kind: pitfall
scope: global
aliases:
- JWT rotation
origin:
  repo: github.com/acme/shop
  head_commit: 1a2b3c4d5e6f
code_refs:
- src/auth.py
- path: src/token.py
  hash: 0123456789ab
votes:
  up: 0
  down: 0
author: claude-code
verified_by: codex
---

Body
"""


def test_new_fields_survive_saving():
    doc = parse_markdown("a.md", FULL)
    assert doc.frontmatter_issues == [] and doc.extra_frontmatter == {}
    assert (doc.id, doc.kind, doc.aliases) == ("01JGFJJZ00000000000000000A", "pitfall", ["JWT rotation"])
    assert [(r.path, r.hash) for r in doc.code_refs] == [
        ("src/auth.py", None),
        ("src/token.py", "0123456789ab"),
    ]
    assert doc.origin.head_commit == "1a2b3c4d5e6f"
    assert (doc.author, doc.verified_by) == ("claude-code", "codex")
    assert serialize_markdown(doc) == FULL


@pytest.mark.parametrize(
    "line",
    ["kind: book", "id: 20260102", "author:\n- '[[Ada]]'\n- '[[Bob]]'", "aliases: 7", "code_refs: true"],
)
def test_properties_with_another_meaning_are_left_alone(line):
    """Other tools use the same property names, for example Obsidian vaults."""
    raw = f"---\ntitle: A\nscope: global\nvotes:\n  up: 0\n  down: 0\n{line}\n---\n\nBody\n"
    doc = parse_markdown("a.md", raw)
    assert doc.frontmatter_issues == []
    assert serialize_markdown(doc) == raw


def test_misspelled_kind_is_reported():
    doc = parse_markdown("a.md", "---\ntitle: A\nkind: pitfal\n---\nBody\n")
    assert "did you mean 'pitfall'" in doc.frontmatter_issues[0].message


def test_checking_a_note_does_not_conflict_with_an_edit():
    """Votes refresh who checked the note and the state of its code references."""
    checked = FULL.replace("codex", "cursor").replace("0123456789ab", "ba9876543210")
    checked = checked.replace("1a2b3c4d5e6f", "ffffffffffff")
    assert edit_hash(checked) == edit_hash(FULL)
    assert edit_hash(FULL.replace("src/auth.py", "src/other.py")) != edit_hash(FULL)


# --- search ---------------------------------------------------------------------------------------


def test_aliases_are_found_like_titles(vault: Vault):
    vault.create("a.md", title="Token refresh", body="Text.", aliases=["JWT rotation"])
    vault.create("b.md", title="Other", body="Long text about crop rotation and one JWT.")
    assert SearchIndex(vault).search("jwt rotation")[0].path == "a.md"


def test_search_can_be_limited_to_a_kind(vault: Vault):
    vault.create("a.md", title="Lease handling", body="x", kind="pitfall")
    vault.create("b.md", title="Lease handling rules", body="x", kind="convention")
    hits = SearchIndex(vault).search("lease handling", kind="pitfall")
    assert [(h.path, h.kind) for h in hits] == [("a.md", "pitfall")]


# --- freshness ------------------------------------------------------------------------------------


def test_some_kinds_stay_fresh_for_longer():
    def overdue(**fields) -> float:
        doc = KnowledgeDoc(path="a.md", title="A", verified_at=_days_ago(200), **fields)
        return days_overdue(doc, 90)

    assert overdue() == pytest.approx(110, abs=1)
    assert overdue(kind="procedure") == pytest.approx(110, abs=1)
    assert overdue(kind="preference") == overdue(kind="decision") == 0
    # Every confirmation is a reason to trust the note for longer
    assert overdue() > overdue(votes=Votes(up=1)) > overdue(votes=Votes(up=3))
    for many in (50, 500):
        assert overdue(votes=Votes(up=many)) == pytest.approx(20, abs=1)


def test_file_date_counts_when_the_note_has_no_dates(vault: Vault):
    vault.ensure_root()
    file = vault.root / "old.md"
    file.write_text("# Old\n\nText about leases.\n", encoding="utf-8")
    long_ago = time.time() - 400 * 86400
    os.utime(file, (long_ago, long_ago))
    assert days_overdue(vault.read("old.md"), 90) == pytest.approx(310, abs=1)
    assert SearchIndex(vault).search("leases")[0].stale
    assert "STALE_UNVERIFIED" in {i.code for i in VaultLinter(vault).run()}


def test_lint_uses_the_same_lifetimes(vault: Vault):
    for name, kind in (("a", "preference"), ("b", "procedure")):
        vault.create(name, title=name, body="x", kind=kind)
        raw = vault.read(name).raw.splitlines()
        raw = [f"verified_at: '{_days_ago(300)}'" if x.startswith("verified_at") else x for x in raw]
        (vault.root / f"{name}.md").write_text("\n".join(raw) + "\n", encoding="utf-8")
    stale = [i.path for i in VaultLinter(vault).run() if i.code == "STALE_UNVERIFIED"]
    assert stale == ["b.md"]


# --- references to code ---------------------------------------------------------------------------


@pytest.fixture()
def shop(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("KOVARA_HOME", str(tmp_path / "home"))
    repo = init_git_repo(tmp_path / "shop", "https://github.com/acme/shop.git")
    (repo / "src").mkdir()
    (repo / "src/auth.py").write_text("one\n", encoding="utf-8")
    monkeypatch.chdir(repo)
    return repo


def _run(*args: str, code: int = 0) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == code, result.output
    return result.output


def _add(*args: str) -> dict:
    return json.loads(_run("add", "auth", "--title", "Auth", "--content", "x", "--json", *args))


def _stale(repo: Path) -> list[tuple[str, str]]:
    vault = Vault(_config())
    return [(p.path, p.problem) for p in stale_code_refs(vault.read("auth"), detect_workspace(repo))]


def _config():
    from kovara.config import KovaraConfig

    return KovaraConfig.load()


def test_changed_code_makes_the_note_doubtful_until_it_is_checked(shop: Path):
    added = _add("--code-ref", "src/auth.py", "--code-ref", "src")
    assert [r["path"] for r in added["code_refs"]] == ["src/auth.py", "src"]
    assert _stale(shop) == []
    # Committing what was just written about is not a change
    subprocess.run(["git", "add", "."], cwd=shop, check=True)
    subprocess.run(["git", "commit", "-qm", "auth"], cwd=shop, check=True)
    assert _stale(shop) == []

    (shop / "src/auth.py").write_text("two\n", encoding="utf-8")
    assert _stale(shop) == [("src/auth.py", "changed")]
    result = runner.invoke(app, ["read", "auth"])
    assert "src/auth.py changed since this note was last checked" in result.stderr
    issues = json.loads(_run("lint", "--json"))["issues"]
    assert [i["path"] for i in issues if i["code"] == "STALE_CODE_REF"] == ["auth.md"]

    _run("vote", "up", "auth")
    assert _stale(shop) == []
    (shop / "src/auth.py").unlink()
    assert _stale(shop) == [("src/auth.py", "missing")]


def test_line_endings_do_not_count_as_a_change(shop: Path):
    _add("--code-ref", "src/auth.py")
    (shop / "src/auth.py").write_bytes(b"one\r\n")
    assert _stale(shop) == []


def test_code_is_only_checked_in_the_repository_of_the_note(shop: Path, tmp_path: Path):
    _add("--code-ref", "src/auth.py")
    other = init_git_repo(tmp_path / "other", "https://github.com/acme/other.git")
    assert _stale(other) == []
    # A vote from elsewhere says nothing about the code either
    (shop / "src/auth.py").write_text("two\n", encoding="utf-8")
    _run("vote", "up", "auth", "--cwd", str(other))
    assert _stale(shop) == [("src/auth.py", "changed")]


def test_code_refs_must_exist_and_stay_inside_the_repository(shop: Path, monkeypatch):
    for ref in ("src/missing.py", "../home", "/etc/hosts", ".git/config"):
        assert ref in _run("add", "b", "--content", "x", "--code-ref", ref, code=1)
    monkeypatch.chdir(shop / "src")
    assert [r["path"] for r in _add("--code-ref", "auth.py:12")["code_refs"]] == ["src/auth.py"]


def test_code_refs_of_another_repository_are_refused(shop: Path, tmp_path: Path):
    _add()
    other = init_git_repo(tmp_path / "other", "https://github.com/acme/other.git")
    args = ("update", "auth", "--code-ref", "README.md", "--cwd", str(other))
    assert "--refresh-origin" in _run(*args, code=1)
    moved = json.loads(_run(*args, "--refresh-origin", "--json"))
    assert moved["origin"]["repo"] == "github.com/acme/other"
    assert [r["path"] for r in moved["code_refs"]] == ["README.md"]


def test_hand_written_refs_are_checked_for_existence(shop: Path):
    _add()
    vault = Vault(_config())
    raw = vault.read("auth").raw.replace("votes:", "code_refs: [src/auth.py, src/gone.py]\nvotes:")
    vault.write_raw("auth", raw)
    assert _stale(shop) == [("src/gone.py", "missing")]
    assert [r.path for r in vault.read("auth").code_refs] == ["src/auth.py", "src/gone.py"]


def test_origin_records_the_commit_and_votes_renew_it(shop: Path):
    first = _add("--code-ref", "src/auth.py")["origin"]["head_commit"]
    head = ["git", "rev-parse", "HEAD"]
    assert subprocess.check_output(head, cwd=shop, text=True).startswith(first)
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "next"], cwd=shop, check=True)
    _run("vote", "up", "auth")
    renewed = Vault(_config()).read("auth").origin.head_commit
    assert renewed != first
    assert subprocess.check_output(head, cwd=shop, text=True).startswith(renewed)


# --- command line ---------------------------------------------------------------------------------


def test_fields_can_be_set_and_removed(shop: Path):
    added = _add("--kind", "pitfall", "--alias", "JWT", "--code-ref", "src/auth.py")
    assert (added["kind"], added["aliases"]) == ("pitfall", ["JWT"])
    assert len(added["id"]) == 26
    changed = json.loads(
        _run("update", "auth", "--kind", "decision", "--alias", "a", "--alias", "b", "--json")
    )
    assert (changed["kind"], changed["aliases"], changed["id"]) == ("decision", ["a", "b"], added["id"])
    cleared = json.loads(
        _run("update", "auth", "--kind", "", "--alias", "", "--code-ref", "", "--json")
    )
    assert (cleared["kind"], cleared["aliases"], cleared["code_refs"]) == (None, [], [])
    assert "book" in _run("update", "auth", "--kind", "book", code=2)


def test_overwriting_keeps_the_identity_of_a_note(shop: Path):
    first = _add()
    assert _add("--overwrite", "--force-new")["id"] == first["id"]


# --- who ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("env", "name"),
    [
        ({}, "agent"),
        ({"AI_AGENT": "claude-code_2-1-358_agent", "CLAUDECODE": "1"}, "claude-code"),
        ({"AI_AGENT": "github-copilot-cli"}, "github-copilot-cli"),
        ({"AI_AGENT": "goose@1.9"}, "goose"),
        ({"CLAUDECODE": "1"}, "claude-code"),
        ({"CODEX_THREAD_ID": "x"}, "codex"),
        ({"CURSOR_AGENT": "1"}, "cursor"),
        ({"OPENCODE": "1"}, "opencode"),
        ({"AI_AGENT": "  \n"}, "agent"),
    ],
)
def test_agents_are_recognized(env, name):
    assert current_agent(env) == name


def test_author_and_checker_are_recorded(shop: Path, monkeypatch):
    for marker in ("AI_AGENT", "CLAUDECODE"):
        monkeypatch.delenv(marker, raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "x")
    assert _add()["author"] == "codex"
    _run("vote", "up", "auth", "--by", "ada")
    doc = Vault(_config()).read("auth")
    assert (doc.author, doc.verified_by) == ("codex", "ada")
    monkeypatch.delenv("CODEX_THREAD_ID")
    _run("vote", "up", "auth")
    assert Vault(_config()).read("auth").verified_by is None  # checked by nobody known
