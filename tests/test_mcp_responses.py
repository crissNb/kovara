"""What agents see from search_kb and read_kb: size limits, trust signals, workspaces and errors."""

from __future__ import annotations

import sys
import threading
import types
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import kovara.mcp_server
from kovara.embeddings import FastEmbedProvider
from kovara.mcp_server import create_mcp_server
from kovara.models import Origin, Relation
from tests.conftest import init_git_repo

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def outside_any_repository(monkeypatch, tmp_path):
    monkeypatch.delenv("KOVARA_CWD", raising=False)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture()
def call(vault):
    async def _call(tool: str, **arguments) -> str:
        result = await create_mcp_server(vault.config).call_tool(tool, arguments)
        content = result.content if hasattr(result, "content") else result[0]
        return content[0].text

    return _call


def _add(vault, path: str, **fields) -> None:
    vault.create(path, **({"title": path, "body": "walrus"} | fields))


def _age(vault, path: str, day: str) -> None:
    """Pretend that a note was last touched on ``day``."""
    file = vault.root / path
    lines = file.read_text(encoding="utf-8").splitlines(keepends=True)
    dated = ("created_at:", "updated_at:", "verified_at:")
    file.write_text(
        "".join(
            f"{line.split(':')[0]}: {day}T00:00:00Z\n" if line.startswith(dated) else line
            for line in lines
        ),
        encoding="utf-8",
    )


# --- read_kb ------------------------------------------------------------------------------------


async def test_long_notes_are_cut_with_an_outline_and_a_way_to_continue(vault, call):
    steps = "\n".join(f"step {i}" for i in range(1, 401))
    _add(vault, "long.md", body=f"# Long\n\n## Steps\n\n{steps}\n\n## Rollback\n\nundo it\n")
    text = await call("read_kb", path="long.md")
    assert "step 60\n" in text
    assert "step 200\n" not in text
    assert "## Rollback (L" in text
    assert "full=true" in text
    assert len(text) < 5000

    next_line = int(text.split("start_line=")[1].split(")")[0].split(",")[0].split()[0])
    rest = await call("read_kb", path="long.md", start_line=next_line, max_lines=1)
    last_shown = max(i for i in range(1, 401) if f"step {i}\n" in text)
    assert f"step {last_shown + 1}\n" in rest

    everything = await call("read_kb", path="long.md", full=True)
    assert "step 400\n" in everything
    assert "undo it" in everything


async def test_a_note_with_one_huge_line_is_cut_too(vault, call):
    _add(vault, "blob.md", body="x" * 40_000)
    text = await call("read_kb", path="blob.md")
    assert len(text) < 6000
    assert "full=true" in text


async def test_reading_from_a_line_stops_after_a_limit(vault, call):
    _add(vault, "long.md", body="\n".join(f"step {i}" for i in range(1, 1001)))
    text = await call("read_kb", path="long.md", start_line=100)
    assert "start_line=350" in text
    assert "step 900\n" not in text


async def test_short_notes_come_without_yaml_unless_asked(vault, call):
    _add(vault, "a.md", title="Walrus care", summary="Feed it fish.", tags=["arctic"])
    text = await call("read_kb", path="a.md")
    assert not text.startswith("---")
    assert "created_at:" not in text
    assert "# Walrus care" in text
    assert "Feed it fish." in text
    assert "tags=arctic" in text
    assert "created_at:" in await call("read_kb", path="a.md", full=True)


async def test_title_is_not_repeated_when_the_note_has_it(vault, call):
    _add(vault, "a.md", title="Walrus care", body="# Walrus care\n\nFish.")
    assert (await call("read_kb", path="a.md")).count("# Walrus care") == 1


async def test_broken_frontmatter_is_announced(vault, call):
    (vault.root / "bad.md").write_text("---\ntitle: [oops\n---\nwalrus\n", encoding="utf-8")
    text = await call("read_kb", path="bad.md")
    assert "[!CAUTION]" in text
    assert "frontmatter" in text.lower()
    assert "title: [oops" in text


async def test_hidden_relations_are_counted(vault, call):
    links = [Relation(target=f"n{i}.md", type="related") for i in range(7)]
    _add(vault, "a.md", relations=links)
    for i in range(6):
        _add(vault, f"b{i}.md", relations=[Relation(target="a.md", type="related")])
    text = await call("read_kb", path="a.md")
    assert "(+3 more)" in text
    assert "(+2 more)" in text


async def test_old_unverified_notes_are_marked_stale(vault, call):
    _add(vault, "old.md")
    _add(vault, "new.md")
    _add(vault, "rule.md", pinned=True)
    for path in ("old.md", "rule.md"):
        _age(vault, path, "2020-01-02")
    found = await call("search_kb", query="walrus")
    by_path = {line.split("`")[1]: line for line in found.splitlines() if "`" in line}
    assert "verified=2020-01-02 [stale]" in by_path["old.md"]
    assert "[stale]" not in by_path["new.md"]
    assert "[stale]" not in by_path["rule.md"]
    assert "verified=2020-01-02 [stale]" in await call("read_kb", path="old.md")


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"path": "nope"}, "not found"),
        ({"path": "../outside"}, "Invalid"),
        ({"path": "a.md", "section": "Nope"}, "Available headings: Setup"),
        ({"path": "a.md", "start_line": 999}, "lines"),
    ],
)
async def test_failed_reads_are_errors_that_say_what_to_do(vault, call, arguments, message):
    _add(vault, "a.md", body="## Setup\n\nx")
    with pytest.raises(ToolError, match=message):
        await call("read_kb", **arguments)


# --- search_kb ----------------------------------------------------------------------------------


async def test_search_filters(vault, call):
    _add(vault, "db/a.md", tags=["sql"])
    _add(vault, "ui/b.md")
    _add(vault, "ui/c.md", scope="project", origin=Origin(repo="github.com/acme/app"))
    _age(vault, "ui/b.md", "2020-01-02")

    async def found(**filters) -> set[str]:
        text = await call("search_kb", query="walrus", include_all_projects=True, **filters)
        return {line.split("`")[1] for line in text.splitlines() if "`" in line and ".md" in line}

    assert await found() == {"db/a.md", "ui/b.md", "ui/c.md"}
    assert await found(directory="ui") == {"ui/b.md", "ui/c.md"}
    assert await found(tag="sql") == {"db/a.md"}
    assert await found(scope="project") == {"ui/c.md"}
    assert await found(since="2021-01-01") == {"db/a.md", "ui/c.md"}
    with pytest.raises(ToolError, match="YYYY-MM-DD"):
        await found(since="last week")


@pytest.mark.parametrize("source", ["cwd", "KOVARA_CWD", "CLAUDE_PROJECT_DIR", "server"])
async def test_search_names_the_workspace_it_used(vault, call, monkeypatch, tmp_path, source):
    repo = init_git_repo(tmp_path / "app", "git@github.com:acme/app.git")
    _add(vault, "ours.md", scope="project", origin=Origin(repo="github.com/acme/app"))
    arguments = {}
    if source == "cwd":
        arguments["cwd"] = str(repo)
    elif source == "server":
        monkeypatch.chdir(repo)
    else:
        monkeypatch.setenv(source, str(repo))
    text = await call("search_kb", query="walrus", **arguments)
    assert "ours.md" in text
    assert "github.com/acme/app" in text.splitlines()[0]
    assert ("pass cwd" in text) == (source == "server")


@pytest.mark.parametrize("value", [None, "${workspaceFolder}", "/no/such/folder"])
async def test_search_without_a_workspace_says_so(vault, call, monkeypatch, value):
    if value:
        monkeypatch.setenv("KOVARA_CWD", value)
    _add(vault, "ours.md", scope="project", origin=Origin(repo="github.com/acme/app"))
    _add(vault, "everyone.md")
    text = await call("search_kb", query="walrus")
    assert "everyone.md" in text
    assert "ours.md" not in text
    assert "pass cwd" in text


async def test_snippet_does_not_repeat_the_title(vault, call):
    _add(vault, "a.md", title="Walrus care", body="# Walrus care\n\nwalrus eat fish")
    assert (await call("search_kb", query="walrus")).count("Walrus care") == 2  # title and section


# --- protocol -----------------------------------------------------------------------------------


def test_server_describes_itself(vault, monkeypatch):
    options = {}
    real = kovara.mcp_server.MCPServer
    monkeypatch.setattr(
        kovara.mcp_server, "MCPServer", lambda **kw: options.update(kw) or real(**kw)
    )
    create_mcp_server(vault.config)
    assert options["website_url"] == "https://github.com/crissNb/kovara"
    assert options["icons"][0].src.startswith("data:image/svg+xml;base64,")
    assert options["cache_hints"]["tools/list"].ttl_ms > 0
    assert "using-kovara-knowledge" in options["instructions"]
    assert "kovara-cli vote" in options["instructions"]
    assert len(options["instructions"]) < 700


def test_packaged_logo_matches_the_plugin():
    ours = ROOT / "src/kovara/assets/logo.svg"
    assert ours.read_bytes() == (ROOT / "plugins/kovara/assets/logo.svg").read_bytes()


def test_model_loading_is_quiet_and_happens_once(monkeypatch, capsys):
    loads = []
    started = threading.Barrier(4)

    class TextEmbedding:
        def __init__(self, model_name):
            print("downloading", model_name)
            loads.append(model_name)

        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    monkeypatch.setitem(
        sys.modules, "fastembed", types.SimpleNamespace(TextEmbedding=TextEmbedding)
    )
    provider = FastEmbedProvider("some/model")

    def query():
        started.wait()
        provider.embed_query("x")

    threads = [threading.Thread(target=query) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert loads == ["some/model"]
    out, err = capsys.readouterr()
    assert out == ""
    assert "downloading" in err
