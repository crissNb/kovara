"""Small edits, moves, deletions and error reporting on the command line."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kovara import __version__
from kovara.cli import app
from kovara.index import SearchIndex
from kovara.lint import VaultLinter
from kovara.models import Origin, Relation
from tests.conftest import init_git_repo

BODY = """# Guide

Intro.

## Setup

Run `make`.

### Linux

Use apt.

## Pitfalls

Old text.
"""


@pytest.fixture(autouse=True)
def home(vault, monkeypatch, tmp_path):
    monkeypatch.setenv("KOVARA_HOME", str(vault.config.home))
    monkeypatch.chdir(tmp_path)


def run(*args: str, stdin: str | None = None, code: int = 0):
    result = CliRunner().invoke(app, list(args), input=stdin)
    assert result.exit_code == code, result.output
    return result


def _add(vault, path: str, **fields) -> None:
    vault.create(path, **({"title": path, "body": "Details."} | fields))


def _body(vault, path: str) -> str:
    return vault.read(path).body.removeprefix("\n")  # the blank line after the frontmatter


# --- update -------------------------------------------------------------------------------------


def test_append_from_stdin_keeps_text_exactly(vault):
    _add(vault, "a.md", body="First.")
    text = "## Lease\n\n`make deploy` costs $5 \"now\"\n"
    run("update", "a.md", "--append", "-", stdin=text)
    assert _body(vault, "a.md") == f"First.\n\n{text}"


def test_append_to_a_section_goes_before_the_next_one(vault):
    _add(vault, "a.md", body=BODY)
    run("update", "a.md", "--section", "Setup", "--append", "-", stdin="Then test.\n")
    body = _body(vault, "a.md")
    assert "Use apt.\n\nThen test.\n\n## Pitfalls" in body
    assert body.replace("Then test.\n\n", "") == BODY


def test_replacing_a_section_keeps_its_heading_and_the_rest(vault):
    _add(vault, "a.md", body=BODY)
    run("update", "a.md", "--section", "pitfalls", "--content", "New text.")
    assert _body(vault, "a.md") == BODY.replace("Old text.", "New text.")
    run("update", "a.md", "--section", "Setup", "--content", "## Setup\n\nRun `just`.")
    body = _body(vault, "a.md")
    assert body.count("## Setup") == 1
    assert "### Linux" not in body
    assert "## Setup\n\nRun `just`.\n\n## Pitfalls" in body


def test_find_and_replace_changes_one_exact_match(vault):
    _add(vault, "a.md", body="port 3000 and port 4000")
    run("update", "a.md", "--find", "port 3000", "--replace", "port 4310")
    assert vault.read("a.md").body.strip() == "port 4310 and port 4000"
    ambiguous = run("update", "a.md", "--find", "port", "--replace", "x", "--json", code=1)
    assert "2 times" in json.loads(ambiguous.stderr)["error"]
    run("update", "a.md", "--find", "missing", "--replace", "x", code=1)
    run("update", "a.md", "--find", " and port 4000", "--replace", "")
    assert vault.read("a.md").body.strip() == "port 4310"


def test_find_and_replace_can_be_limited_to_a_section(vault):
    _add(vault, "a.md", body="## A\n\nport 1\n\n## B\n\nport 1\n")
    run("update", "a.md", "--section", "B", "--find", "port 1", "--replace", "port 2")
    assert _body(vault, "a.md") == "## A\n\nport 1\n\n## B\n\nport 2\n"


@pytest.mark.parametrize(
    "options",
    [
        ("--content", "x", "--append", "y"),
        ("--file", "f.md", "--content", "x"),
        ("--find", "x"),
        ("--replace", "x"),
        ("--find", "x", "--replace", "y", "--append", "z"),
        ("--section", "Setup"),
    ],
)
def test_conflicting_options_are_usage_errors(vault, options):
    _add(vault, "a.md", body=BODY)
    run("update", "a.md", *options, code=2)
    assert _body(vault, "a.md") == BODY


def test_expected_hash_detects_changes_by_someone_else(vault):
    _add(vault, "a.md")
    seen = json.loads(run("read", "a.md", "--json").stdout)["content_hash"]
    changed = run("update", "a.md", "--append", "mine", "--expected-hash", seen, "--json")
    current = json.loads(changed.stdout)["content_hash"]
    assert current != seen
    conflict = run(
        "update", "a.md", "--append", "lost", "--expected-hash", seen, "--json", code=4
    )
    error = json.loads(conflict.stderr)
    assert error["code"] == "CONFLICT"
    assert "read" in error["error"]
    assert "lost" not in _body(vault, "a.md")


def test_votes_do_not_conflict_with_an_edit(vault):
    _add(vault, "a.md")
    seen = json.loads(run("read", "a.md", "--json").stdout)["content_hash"]
    run("vote", "up", "a.md")
    run("update", "a.md", "--append", "mine", "--expected-hash", seen)
    assert vault.read("a.md").votes.up == 1


def test_section_edits_never_guess(vault):
    _add(vault, "a.md", body="## API\n\n### Setup\n\none\n\n## CLI\n\n### Setup\n\ntwo\n")
    before = _body(vault, "a.md")
    twice = run("update", "a.md", "--section", "Setup", "--content", "x", "--json", code=1)
    assert "'CLI > Setup'" in json.loads(twice.stderr)["error"]
    run("update", "a.md", "--section", "Set", "--content", "x", code=1)
    assert _body(vault, "a.md") == before
    run("update", "a.md", "--section", "CLI > Setup", "--content", "three")
    assert _body(vault, "a.md") == before.replace("two", "three")


@pytest.mark.parametrize("option", ["--append", "--content", "--file"])
def test_empty_input_never_wipes_a_note(vault, option):
    _add(vault, "a.md", body="Keep me.")
    run("update", "a.md", option, "-", stdin="\n", code=1)
    assert "Keep me." in _body(vault, "a.md")


def test_refresh_origin_follows_a_moved_project(vault, tmp_path):
    _add(vault, "a.md", scope="project", origin=Origin(path=str(tmp_path / "gone")))
    moved = tmp_path / "moved"
    moved.mkdir()
    run("update", "a.md", "--refresh-origin", "--cwd", str(moved))
    origin = vault.read("a.md").origin
    assert Path(origin.path).resolve() == moved.resolve()


def test_refresh_origin_follows_a_renamed_repository(vault, tmp_path):
    _add(
        vault,
        "a.md",
        scope="project",
        origin=Origin(repo="github.com/acme/old"),
        applies_to=["github.com/acme/old", "github.com/acme/web"],
    )
    repo = init_git_repo(tmp_path / "repo", "https://github.com/acme/new.git")
    run("update", "a.md", "--refresh-origin", "--cwd", str(repo))
    note = vault.read("a.md")
    assert note.origin.repo == "github.com/acme/new"
    assert note.applies_to == ["github.com/acme/new", "github.com/acme/web"]


def test_unreadable_file_is_an_error_not_a_crash(vault):
    _add(vault, "a.md")
    result = run("update", "a.md", "--file", "missing.md", "--json", code=1)
    assert json.loads(result.stderr)["code"] == "IO"


# --- links --------------------------------------------------------------------------------------


def test_move_rewrites_short_and_relative_wikilinks(vault):
    _add(vault, "a/target.md")
    _add(vault, "b/short.md", body="See [[target]], [[target|the note]] and [[target#Setup]].")
    _add(vault, "a/near.md", body="See [[./target]] and [md](./target.md#x).")
    _add(vault, "b/far.md", body="See [[../a/target]].")
    run("mv", "a/target.md", "c/new.md")
    assert vault.read("b/short.md").body.strip() == (
        "See [[c/new]], [[c/new|the note]] and [[c/new#Setup]]."
    )
    assert vault.read("a/near.md").body.strip() == "See [[c/new]] and [md](../c/new.md#x)."
    assert vault.read("b/far.md").body.strip() == "See [[c/new]]."
    assert not [i for i in VaultLinter(vault).run() if i.code == "BROKEN_LINK"]


def test_moving_a_note_keeps_its_own_relative_wikilinks_working(vault):
    _add(vault, "a/b.md")
    _add(vault, "a/moving.md", body="See [[./b]] and [[b]].")
    run("mv", "a/moving.md", "x/y/moving.md")
    assert "[[a/b]]" in vault.read("x/y/moving.md").body
    assert not [i for i in VaultLinter(vault).run() if i.code == "BROKEN_LINK"]


def test_move_leaves_an_ambiguous_short_link_alone(vault):
    _add(vault, "a/target.md")
    _add(vault, "b/target.md")
    _add(vault, "c.md", body="[[target]]")
    run("mv", "a/target.md", "a/other.md")
    assert vault.read("c.md").body.strip() == "[[target]]"


def test_moving_a_note_updates_links_to_itself_and_short_relations(vault):
    _add(vault, "a/target.md", body="[[target#Setup]] and [up](./target.md#Setup)")
    _add(vault, "b.md", relations=[Relation(target="target.md", type="depends_on")])
    run("mv", "target", "c/new.md")
    assert _body(vault, "c/new.md").strip() == "[[c/new#Setup]] and [up](./new.md#Setup)"
    assert vault.read("b.md").relations[0].target == "c/new.md"


def test_move_keeps_short_links_that_still_work(vault):
    _add(vault, "a/target.md")
    _add(vault, "b.md", body="[[target]]")
    result = json.loads(run("mv", "a/target.md", "c/target.md", "--json").stdout)
    assert result["rewritten_backlinks"] == []
    assert not [i for i in VaultLinter(vault).run() if i.code == "BROKEN_LINK"]


def test_a_link_is_picked_up_when_its_target_appears_later(vault):
    index = SearchIndex(vault)
    _add(vault, "a.md", body="[[later]]")
    index.sync()
    _add(vault, "deep/later.md")
    assert [e["source"] for e in index.get_indexed_edges("deep/later.md")[1]] == ["a.md"]
    vault.move("deep/later.md", "other/later.md")
    assert [e["source"] for e in index.get_indexed_edges("other/later.md")[1]] == ["a.md"]


def test_rename_that_only_changes_case(vault):
    _add(vault, "db/sqlite.md")
    _add(vault, "a.md", relations=[Relation(target="db/sqlite.md", type="related")])
    run("mv", "db/sqlite.md", "db/SQLite.md")
    assert os.listdir(vault.root / "db") == ["SQLite.md"]
    assert vault.read("a.md").relations[0].target == "db/SQLite.md"


def test_case_rename_is_recorded_in_git(vault):
    _add(vault, "db/sqlite.md")
    vault.git.init_repo()
    vault.config.git.auto_commit = True
    vault.move("db/sqlite.md", "db/SQLite.md")
    assert vault.git._run(["ls-files", "db"]).stdout.split() == ["db/SQLite.md"]
    assert vault.git.status() == []


def test_changes_need_the_right_folder(vault):
    _add(vault, "python/uv-guide.md")
    error = json.loads(run("rm", "rust/uv-guide", "--json", code=3).stderr)
    assert error["candidates"] == ["python/uv-guide.md"]
    assert vault.exists("python/uv-guide.md")
    run("read", "rust/uv-guide")


def test_linking_to_a_missing_note_is_an_error(vault):
    _add(vault, "a.md")
    run("link", "a.md", "nowhere.md", code=3)
    assert vault.read("a.md").relations == []


def test_delete_names_the_notes_that_link_there(vault):
    _add(vault, "db/a.md")
    _add(vault, "b.md", relations=[Relation(target="db/a.md", type="depends_on")])
    preview = json.loads(run("rm", "a", "--dry-run", "--json").stdout)
    assert preview == {"deleted": "db/a.md", "broken_backlinks": ["b.md"], "dry_run": True}
    assert vault.exists("db/a.md")
    result = json.loads(run("rm", "a", "--json").stdout)
    assert (result["deleted"], result["broken_backlinks"]) == ("db/a.md", ["b.md"])
    assert not vault.exists("db/a.md")


# --- finding notes and reporting errors ---------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        ("read", "uv-guide"),
        ("update", "uv-guide", "--summary", "s"),
        ("vote", "up", "uv-guide"),
        ("votes", "uv-guide"),
        ("adjacent", "uv-guide"),
        ("relations", "uv-guide"),
        ("link", "uv-guide", "other"),
        ("unlink", "uv-guide", "other"),
        ("mv", "uv-guide", "python/uv.md"),
        ("rm", "uv-guide"),
    ],
)
def test_every_command_finds_a_note_by_its_file_name(vault, command):
    _add(vault, "python/uv-guide.md")
    _add(vault, "tools/other.md")
    run(*command, "--json")
    if command[0] == "link":
        assert vault.read("python/uv-guide.md").relations[0].target == "tools/other.md"


@pytest.mark.parametrize("command", ["read", "update", "vote", "rm", "mv", "adjacent", "relations"])
def test_unknown_notes_give_the_same_error_everywhere(vault, command):
    _add(vault, "python/uv-guide.md")
    arguments = {"vote": ("vote", "up", "uv-guid"), "mv": ("mv", "uv-guid", "x")}
    result = run(*arguments.get(command, (command, "uv-guid")), "--json", code=3)
    error = json.loads(result.stderr)
    assert error["code"] == "NOT_FOUND"
    assert error["candidates"] == ["python/uv-guide.md"]
    assert result.stdout == ""


def test_ambiguous_names_list_the_choices(vault):
    _add(vault, "a/x.md")
    _add(vault, "b/x.md")
    error = json.loads(run("read", "x", "--json", code=3).stderr)
    assert (error["code"], error["candidates"]) == ("AMBIGUOUS", ["a/x.md", "b/x.md"])


def test_error_codes(vault):
    _add(vault, "a.md")
    _add(vault, "b.md")
    exists = run("add", "a.md", "--content", "x", "--json", code=4)
    assert json.loads(exists.stderr)["code"] == "EXISTS"
    assert json.loads(run("mv", "a.md", "b.md", "--json", code=4).stderr)["code"] == "EXISTS"
    token = "gh" + "p_" + "a1B2" * 9
    secret = run("add", "c.md", "--content", f"token {token}", "--json", code=5)
    error = json.loads(secret.stderr)
    assert error["code"] == "SECRET_DETECTED"
    assert token not in secret.output
    (vault.root / "bad.md").write_text("---\ntitle: [x\n---\nbody", encoding="utf-8")
    bad = run("update", "bad.md", "--summary", "s", "--json", code=5)
    assert json.loads(bad.stderr)["code"] == "MALFORMED_FRONTMATTER"
    assert "Error:" in run("read", "nope", code=3).stderr


def test_read_json_returns_only_the_requested_part(vault):
    _add(vault, "a.md", body=BODY)
    section = json.loads(run("read", "a.md", "--section", "Pitfalls", "--json").stdout)
    assert section["content"].startswith("## Pitfalls")
    assert "Intro." not in json.dumps(section)
    start, end = section["lines"]
    lines = json.loads(
        run("read", "a.md", "--start-line", str(start), "--max-lines", "1", "--json").stdout
    )
    assert (lines["content"], lines["lines"]) == ("## Pitfalls", [start, start])
    assert end > start


def test_read_warns_about_doubtful_notes_without_changing_the_text(vault):
    _add(vault, "a.md", body="port 3000")
    _add(vault, "b.md", relations=[Relation(target="a.md", type="supersedes")])
    for reason in ("wrong port", "nothing listens there"):
        run("vote", "down", "a.md", "--reason", reason)
    shown = run("read", "a.md")
    assert shown.stdout.strip() == vault.read("a.md").raw.strip()
    assert "Superseded by: b.md" in shown.stderr
    assert 'kovara-cli vote down a.md --reason "<what is wrong>"' in shown.stderr
    warnings = json.loads(run("read", "a.md", "--json").stdout)["warnings"]
    assert len(warnings) == 2
    assert json.loads(run("read", "b.md", "--json").stdout)["warnings"] == []


def test_json_shapes_do_not_depend_on_options(vault):
    _add(vault, "db/deep/a.md")
    flat = json.loads(run("ls", "--json").stdout)
    deep = json.loads(run("ls", "--recursive", "--json").stdout)
    assert flat["directories"] == [{"name": "db", "path": "db", "doc_count": 1}]
    assert [d["path"] for d in deep["directories"]] == ["db", "db/deep"]
    assert deep["directories"][0] == flat["directories"][0]
    assert set(json.loads(run("lint", "--json").stdout)) == {"issues", "pruned_dirs"}
    assert set(json.loads(run("lint", "--prune-empty-dirs", "--json").stdout)) == {
        "issues",
        "pruned_dirs",
    }


def test_listing_an_unknown_folder_is_an_error(vault):
    _add(vault, "db/a.md")
    assert json.loads(run("ls", "dbs", "--json", code=3).stderr)["code"] == "NOT_FOUND"


# --- housekeeping -------------------------------------------------------------------------------


def test_finder_files_do_not_keep_empty_folders_alive(vault):
    vault.ensure_root()
    for name, files in {"junk": [".DS_Store"], "kept": [".gitkeep"], "nested/x": []}.items():
        folder = vault.root / name
        folder.mkdir(parents=True)
        for file in files:
            (folder / file).write_text("", encoding="utf-8")

    def reported() -> set[str]:
        return {i.path for i in VaultLinter(vault).run() if i.code == "EMPTY_DIR"}

    assert reported() == {"junk", "nested", "nested/x"}
    preview = json.loads(run("prune", "--dry-run", "--json").stdout)
    assert set(preview["pruned_dirs"]) == {"junk", "nested", "nested/x"}
    assert (vault.root / "junk").exists()
    run("prune")
    assert reported() == set()
    assert {p.name for p in vault.root.iterdir() if p.is_dir()} == {"kept"}


def test_deleting_the_last_note_removes_a_folder_with_finder_files(vault):
    _add(vault, "db/a.md")
    (vault.root / "db" / ".DS_Store").write_text("", encoding="utf-8")
    vault.delete("db/a.md")
    assert not (vault.root / "db").exists()


def test_version():
    assert run("--version").stdout.strip() == f"kovara {__version__}"


def test_git_status_diff_commit_and_restore_preview(vault):
    not_yet = run("git", "status", "--json", code=1)
    assert json.loads(not_yet.stderr)["code"] == "GIT"
    _add(vault, "a.md", body="first")
    run("git", "init")
    assert json.loads(run("git", "status", "--json").stdout)["changes"] == []

    _add(vault, "b.md")
    vault.update("a.md", body="second")
    changes = json.loads(run("git", "status", "--json").stdout)["changes"]
    assert {(c["path"], c["state"]) for c in changes} == {("a.md", "modified"), ("b.md", "new")}
    diff = run("git", "diff", "a.md").stdout
    assert "-first" in diff
    assert "+second" in diff

    committed = json.loads(run("git", "commit", "-m", "try", "a.md", "--json").stdout)
    assert committed["committed"] == ["a.md"]
    left = json.loads(run("git", "status", "--json").stdout)["changes"]
    assert [c["path"] for c in left] == ["b.md"]
    run("git", "commit", "-m", "rest")
    assert json.loads(run("git", "status", "--json").stdout)["changes"] == []
    assert json.loads(run("git", "commit", "-m", "none", "--json").stdout)["committed"] == []

    preview = run("git", "restore", "HEAD~2", "a.md", "--dry-run")
    assert "+first" in preview.stdout
    assert vault.read("a.md").body.strip() == "second"


def test_git_restore_finds_notes_by_name_and_reports_unknown_ones(vault):
    _add(vault, "ops/deploy.md", body="first")
    run("git", "init")
    vault.update("ops/deploy.md", body="second")
    assert "+first" in run("git", "restore", "HEAD", "deploy", "--dry-run").stdout
    for options in ((), ("--dry-run",)):
        unknown = run("git", "restore", "HEAD", "nope", *options, "--json", code=1)
        assert "nope.md" in json.loads(unknown.stderr)["error"]
    run("git", "restore", "HEAD", "deploy")
    assert vault.read("ops/deploy.md").body.strip() == "first"


def test_git_commands_do_not_touch_a_surrounding_repository(vault, tmp_path):
    init_git_repo(tmp_path, "https://example.com/x/y.git")
    _add(vault, "a.md")
    run("git", "commit", "-m", "x", "--json", code=1)
