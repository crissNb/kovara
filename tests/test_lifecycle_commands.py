"""Merging, replacing and archiving notes, and the plan for cleaning up a vault."""

from __future__ import annotations

import json
import shlex
from datetime import date, timedelta

import pytest
import typer
from typer.testing import CliRunner

from kovara.cli import app
from kovara.index import SearchIndex
from kovara.lint import VaultLinter
from kovara.mcp_server import create_mcp_server
from kovara.models import CodeRef, Relation
from kovara.usage import UsageLog
from kovara.vault import Vault
from kovara.voting import VoteStore

runner = CliRunner()


@pytest.fixture(autouse=True)
def home(vault, monkeypatch, tmp_path):
    monkeypatch.setenv("KOVARA_HOME", str(vault.config.home))
    monkeypatch.chdir(tmp_path)


def run(*args: str, stdin: str | None = None, fails: bool = False):
    result = runner.invoke(app, list(args), input=stdin)
    assert (result.exit_code != 0) == fails, result.output
    if not fails and "--json" in args:
        return json.loads(result.stdout)
    return result.output


def _paths(vault: Vault, query: str) -> list[str]:
    return [h.path for h in SearchIndex(vault).search(query)]


# --- merge --------------------------------------------------------------------------------------


@pytest.fixture()
def pair(vault):
    vault.create(
        "tools/uv.md",
        title="uv tools",
        summary="Run tools with uvx.",
        body="# uv tools\n\nUse `uvx`. See [other](./ruff.md).",
        tags=["tools"],
        aliases=["uvx"],
        relations=[Relation(target="python/uv.md"), Relation(target="tools/ruff.md")],
        code_refs=[CodeRef(path="a.py", hash="1")],
    )
    vault.create("tools/ruff.md", title="ruff", summary="s", body="Text.")
    vault.create("python/uv.md", title="uv", summary="Packages.", body="Run `uv sync`.", tags=["python"])
    vault.create(
        "index.md",
        title="Index",
        summary="s",
        body="See [[tools/uv]] and [[python/uv]].",
        relations=[Relation(target="tools/uv.md"), Relation(target="python/uv.md")],
    )
    return vault


def test_merging_keeps_both_texts_and_everything_that_points_to_them(pair):
    votes = VoteStore(pair)
    votes.vote("tools/uv.md", "down", reason="Old flag", by="codex")
    votes.vote("python/uv.md", "up", by="cursor")
    report = run("merge", "tools/uv", "python/uv", "--json")
    assert report["merged_into"] == "python/uv.md"
    assert report["rewritten_backlinks"] == ["index.md"]
    assert not pair.exists("tools/uv.md")

    doc = pair.read("python/uv.md")
    assert doc.body.strip() == (
        "Run `uv sync`.\n\n## uv tools\n\nUse `uvx`. See [other](../tools/ruff.md)."
    )
    assert (doc.title, doc.summary) == ("uv", "Packages.")
    assert doc.tags == ["python", "tools"]
    assert doc.aliases == ["uv tools", "uvx"]
    assert [r.target for r in doc.relations] == ["tools/ruff.md"]
    assert [ref.path for ref in doc.code_refs] == ["a.py"]
    assert (doc.votes.up, doc.votes.down) == (1, 1)

    index = pair.read("index.md")
    assert index.body.strip() == "See [[python/uv]] and [[python/uv]]."
    assert [r.target for r in index.relations] == ["python/uv.md"]
    assert not {i.code for i in VaultLinter(pair).run()} & {"BROKEN_LINK", "VOTE_LEDGER_DRIFT"}
    assert VoteStore(pair).assess(doc).reasons == ["Old flag"]


def test_a_rewritten_text_can_take_the_place_of_both(pair):
    run(
        "merge", "tools/uv", "python/uv", "--content", "-", "--summary", "All about uv.",
        stdin="One text about uv.",
    )
    doc = pair.read("python/uv.md")
    assert (doc.body.strip(), doc.summary) == ("One text about uv.", "All about uv.")


def test_a_merge_can_be_previewed(pair):
    before = {d.path: d.raw for d in pair.list_docs()}
    report = run("merge", "tools/uv", "python/uv", "--dry-run", "--json")
    assert report["dry_run"] is True
    assert "## uv tools" in report["body"]
    assert {d.path: d.raw for d in pair.list_docs()} == before


def test_merging_points_out_a_summary_that_only_covers_one_note(pair):
    for extra in (["--dry-run"], []):
        hint = run("merge", "tools/uv", "python/uv", *extra).splitlines()[-1]
        assert "Packages." in hint and "--summary" in hint
    run("add", "tools/uv", "--title", "uv", "--summary", "s", "--content", "x", "--force-new")
    output = run("merge", "tools/uv", "python/uv", "--summary", "Both.", "--dry-run")
    assert "still" not in output.splitlines()[-1]


@pytest.mark.parametrize("target", ["tools/uv", "missing"])
def test_merges_that_make_no_sense_are_refused(pair, target):
    run("merge", "tools/uv", target, fails=True)
    assert pair.exists("tools/uv.md")


def test_text_is_not_merged_into_a_note_nobody_finds(pair):
    pair.update("python/uv.md", status="archived")
    assert "archived" in run("merge", "tools/uv", "python/uv", fails=True)
    assert pair.exists("tools/uv.md")


def test_merging_warns_when_the_text_no_longer_holds_everywhere(pair):
    pair.update("python/uv.md", scope="project", applies_to=["github.com/a/b"])
    assert "--scope global" in run("merge", "tools/uv", "python/uv")


def test_merge_checks_all_new_text_for_secrets(pair):
    secret = "npm_" + "a1B2" * 9
    for option in ("--content", "--summary"):
        assert "npm token" in run("merge", "tools/uv", "python/uv", option, secret, fails=True)
    assert secret not in pair.read("python/uv.md").raw


# --- supersede and archive ----------------------------------------------------------------------


def test_a_newer_note_takes_over(vault):
    vault.create("old.md", title="Deploy with make", summary="Deploy.", body="Deploy text.")
    vault.create("new.md", title="Deploy with just", summary="Deploy.", body="Deploy text.")
    run("supersede", "new", "old", "--note", "Makefile was removed")
    old, new = vault.read("old.md"), vault.read("new.md")
    assert old.status == "superseded"
    assert [(r.type, r.target, r.note) for r in new.relations] == [
        ("supersedes", "old.md", "Makefile was removed")
    ]
    assert _paths(vault, "deploy") == ["new.md"]
    assert "SUPERSEDED_ACTIVE" not in {i.code for i in VaultLinter(vault).run()}
    # The other way round would leave no current note
    assert "supersede" in run("supersede", "old", "new", fails=True)
    assert vault.read("new.md").status == "active"


def test_archived_notes_leave_the_results_but_not_the_vault(vault):
    for name in ("a", "b", "c"):
        vault.create(f"{name}.md", title=f"Lease {name}", summary="Lease.", body="x")
    assert run("archive", "a", "b", "--json")["archived"] == ["a.md", "b.md"]
    assert _paths(vault, "lease") == ["c.md"]
    assert vault.read("a.md").status == "archived"
    run("archive", "a", "missing", fails=True)
    run("archive", "a", "--undo")
    assert set(_paths(vault, "lease")) == {"a.md", "c.md"}


# --- recent -------------------------------------------------------------------------------------


def _date(vault: Vault, path: str, **days: int) -> None:
    file = vault.root / path
    lines = file.read_text(encoding="utf-8").splitlines(keepends=True)
    for i, line in enumerate(lines):
        for field, ago in days.items():
            if line.startswith(f"{field}:"):
                lines[i] = f"{field}: {date.today() - timedelta(days=ago)}T08:00:00Z\n"
    file.write_text("".join(lines), encoding="utf-8")


def test_recent_changes_are_listed_newest_first(vault):
    for name in ("added", "changed", "old"):
        vault.create(f"{name}.md", title=name, summary=f"About {name}.", body="x", by="codex")
    _date(vault, "added.md", created_at=2, updated_at=2)
    _date(vault, "changed.md", created_at=40, updated_at=1)
    _date(vault, "old.md", created_at=40, updated_at=30)
    listed = run("recent", "--json")
    assert [(n["path"], n["change"]) for n in listed] == [
        ("changed.md", "changed"),
        ("added.md", "added"),
    ]
    assert listed[1]["author"] == "codex"
    assert len(run("recent", "--since", "60d", "--json")) == 3
    assert len(run("recent", "--since", str(date.today() - timedelta(days=1)), "--json")) == 1
    assert "About changed." in run("recent")
    run("recent", "--since", "soon", fails=True)


# --- consolidate --------------------------------------------------------------------------------


def test_relative_dates_are_reported(vault):
    vault.create(
        "a.md",
        title="A",
        summary="s",
        body="We changed this yesterday.\n\n`git log --since='2 days ago'` works.\n\n"
        "```\nlast week\n```\n\nIt broke 3 weeks ago.",
    )
    vault.create("b.md", title="B", summary="s", body="Rotate keys every month. Today is fine.")
    found = [i for i in VaultLinter(vault).run() if i.code == "RELATIVE_DATE"]
    assert [i.path for i in found] == ["a.md"]
    assert [(f["line"], f["text"]) for f in found[0].details["found"]] == [
        (vault.read("a.md").raw.splitlines().index("We changed this yesterday.") + 1, "yesterday"),
        (vault.read("a.md").raw.splitlines().index("It broke 3 weeks ago.") + 1, "3 weeks ago"),
    ]
    assert str(date.today()) in found[0].message


def test_the_plan_names_what_to_do_and_changes_nothing(vault):
    vault.create("db/wal.md", title="SQLite WAL mode", summary="Use WAL mode for SQLite.", body="x")
    vault.create("notes/wal.md", title="SQLite WAL", summary="Use WAL mode for SQLite.", body="y")
    vault.create("wrong.md", title="Port", summary="Port 3000.", body="Port 3000.")
    for by in ("codex", "cursor"):
        VoteStore(vault).vote("wrong.md", "down", reason="It is 4310", by=by)
    vault.create("date.md", title="Outage", summary="s", body="It broke yesterday.")
    vault.create("noise.md", title="Noise", summary="s", body="z")
    raw = vault.read("noise.md").raw
    SearchIndex(vault).sync()
    for _ in range(12):
        UsageLog(vault.config).record("found", ["noise.md"])
    before = {d.path: d.raw for d in vault.list_docs()}

    plan = run("consolidate", "--plan", "--json")
    steps = {(s["action"], tuple(s["paths"])): s for s in plan["steps"]}
    assert ("correct", ("wrong.md",)) in steps
    assert "It is 4310" in steps["correct", ("wrong.md",)]["why"]
    assert ("merge", ("db/wal.md", "notes/wal.md")) in steps
    assert ("date", ("date.md",)) in steps
    assert ("sharpen or archive", ("noise.md",)) in steps
    # What is wrong comes before what is untidy
    assert plan["steps"][0]["action"] == "correct"
    assert plan["undo"]
    assert {d.path: d.raw for d in vault.list_docs()} == before
    assert raw in before.values()

    for step in plan["steps"]:
        command = shlex.split(step["command"])
        assert command[0] == "kovara-cli"
        options = {param for c in typer.main.get_command(app).commands[command[1]].params for param in c.opts}
        assert {word for word in command if word.startswith("--")} <= options
    text = run("consolidate")
    assert "wrong.md" in text and "kovara-cli" in text


def test_a_tidy_vault_needs_no_plan(vault):
    vault.create("a.md", title="A", summary="s", body="x")
    assert run("consolidate", "--json")["steps"] == []
    assert "Nothing to do" in run("consolidate")


# --- folder descriptions ------------------------------------------------------------------------


async def test_results_say_what_their_folder_is_about(vault):
    vault.create("db/_index.md", title="Databases", summary="For the shop only, SQLite 3.50.", body="x")
    vault.create("db/deep/wal.md", title="WAL", summary="Use WAL.", body="x")
    vault.create("db/locks.md", title="WAL locks", summary="WAL locks.", body="x")
    vault.create("other/wal.md", title="WAL elsewhere", summary="WAL.", body="x")
    result = await create_mcp_server(vault.config).call_tool("search_kb", {"query": "wal"})
    text = result.content[0].text
    assert text.count("For the shop only, SQLite 3.50.") == 1
    assert "`db/`" in text
    assert "For the shop only, SQLite 3.50." in run("search", "wal")
    assert "For the shop only, SQLite 3.50." in run("tree")
    codes = {i.code for i in VaultLinter(vault).run() if i.path == "db/_index.md"}
    assert "ORPHAN_DOC" not in codes
