"""Query parsing, fusion, lifecycle filtering and overall retrieval quality."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from typer.testing import CliRunner

from evals.retrieval.corpus import DEV, TEST
from evals.retrieval.run import build_index, evaluate
from kovara.cli import app
from kovara.embeddings import prompts_for
from kovara.index import SearchIndex
from kovara.lint import VaultLinter
from kovara.markdown import parse_markdown, serialize_markdown
from kovara.mcp_server import create_mcp_server
from kovara.models import Origin, Relation, WorkspaceIdentity
from kovara.query import identifier_words, parse_query


@pytest.fixture()
def index(vault) -> SearchIndex:
    return SearchIndex(vault)


def _add(vault, path: str, **fields) -> None:
    vault.create(path, **({"title": path, "body": "Details."} | fields))


def _paths(index: SearchIndex, query: str, **kwargs) -> list[str]:
    return [h.path for h in index.search(query, **kwargs)]


# --- quality ------------------------------------------------------------------------------------


def test_keyword_retrieval_quality_does_not_regress(tmp_path):
    index = build_index(tmp_path)
    for queries in (DEV, TEST):
        result = evaluate(index, queries)
        kinds = result["by_kind"]
        exact = [kinds[k] for k in ("identifier", "subtoken", "short", "section", "filter")]
        assert min(exact) >= 0.95, kinds
        assert result["mrr"] >= 0.85, result
        assert result["extra"] <= 2.0, result
        assert result["noise"] <= 0.5, result
        assert result["section"] >= 0.8, result


# --- identifiers and query syntax ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("call getUserName()", "get user name"),
        ("HTTPServerError", "http server error"),
        ("parseV2Token", "parse v2 token"),
        ("plain snake_case words", ""),
        ("C++ and C# and .NET", "cplusplus csharp dotnet"),
    ],
)
def test_identifier_words(text, words):
    assert identifier_words(text) == words


def test_identifiers_match_whole_and_by_parts(vault, index):
    _add(vault, "a.md", body="Call `getUserName` first.")
    _add(vault, "b.md", body="Set `retry_backoff_ms` high.")
    _add(vault, "c.md", body="Unrelated text about gardening.")
    for query in ("getUserName", "user name", "get_user_name"):
        assert _paths(index, query)[:1] == ["a.md"], query
    for query in ("retry_backoff_ms", "retryBackoffMs", "retry backoff"):
        assert _paths(index, query)[:1] == ["b.md"], query


def test_symbol_languages_are_distinct(vault, index):
    _add(vault, "cpp.md", body="Notes on C++ templates.")
    _add(vault, "cs.md", body="Notes on C# records.")
    _add(vault, "c.md", body="Notes on the C preprocessor and common cases.")
    assert _paths(index, "C++") == ["cpp.md"]
    assert _paths(index, "c#") == ["cs.md"]


def test_short_words_are_not_prefixes(vault, index):
    _add(vault, "go.md", body="Go modules.")
    _add(vault, "google.md", body="Google governance goals.")
    assert _paths(index, "go") == ["go.md"]
    assert _paths(index, "govern") == ["google.md"]


def test_quoted_phrases_and_exclusions(vault, index):
    _add(vault, "a.md", body="Use the dead letter queue.")
    _add(vault, "b.md", body="A letter about a dead queue, from legacy times.")
    assert _paths(index, '"dead letter queue"') == ["a.md"]
    assert _paths(index, "queue -legacy") == ["a.md"]


def test_command_flags_are_search_terms_not_exclusions():
    for query in ("rm -rf", "git push --force", "tar -xzf file"):
        assert parse_query(query).excluded == [], query
    assert parse_query("-legacy").excluded == []  # nothing else to search for


@pytest.mark.parametrize("query", ['"', '""', "AND OR NOT", "a:b^c*", "(((", "x" * 50_000, "'; --", "\x00"])
def test_hostile_queries_never_raise(vault, index, query):
    _add(vault, "a.md")
    index.search(query)


def test_directory_filter_treats_wildcards_literally(vault, index):
    _add(vault, "a_b/x.md", body="walrus")
    _add(vault, "acb/x.md", body="walrus")
    assert _paths(index, "walrus", directory="a_b") == ["a_b/x.md"]


# --- filters are applied before limits ----------------------------------------------------------


def test_other_projects_cannot_crowd_out_results(vault, index):
    for i in range(300):
        _add(
            vault,
            f"other/{i}.md",
            title="walrus walrus",
            summary="walrus",
            scope="project",
            origin=Origin(repo="github.com/x/other"),
        )
    _add(vault, "mine.md", body="A long text that mentions the walrus only once. " * 5)
    ws = WorkspaceIdentity(cwd="/w", repo="github.com/x/mine")
    assert _paths(index, "walrus", workspace=ws) == ["mine.md"]
    assert _paths(index, "walrus", workspace=ws, tag="nope") == []


def test_tag_filter_ignores_case(vault, index):
    _add(vault, "a.md", body="walrus", tags=["SQLite"])
    _add(vault, "b.md", body="walrus")
    assert _paths(index, "walrus", tag="sqlite") == ["a.md"]
    vault.update("a.md", remove_tags=["sqlite"])
    assert _paths(index, "walrus", tag="sqlite") == []


# --- relevance and snippets ---------------------------------------------------------------------


def test_weak_matches_are_dropped(vault, index):
    _add(vault, "a.md", title="Kafka partition rebalancing", body="Kafka partition strategy.")
    for i in range(12):
        _add(vault, f"n{i}.md", title=f"Note {i}", body="A deployment strategy for services.")
    assert _paths(index, "kafka partition rebalancing strategy") == ["a.md"]


def test_snippet_shows_the_match_not_a_link(vault, index):
    filler = "Intro with a [link](https://example.com) and a [x] box. " + "Filler sentence. " * 40
    _add(vault, "a.md", summary="The summary.", body=filler + "\n\nThe walrus sleeps here.")
    snippet = index.search("walrus")[0].snippet
    assert "walrus sleeps" in snippet
    assert "\x01" not in snippet
    # Matched by title only: the summary says more than the start of the body
    assert index.search("a.md")[0].snippet == "The summary."


def test_long_sections_are_split_with_precise_lines(vault, index):
    body = "\n\n".join(f"Paragraph {i} about ordinary things in the system." for i in range(200))
    body = body.replace("Paragraph 150 about", "Paragraph 150 walrus about")
    _add(vault, "long.md", body=body)
    hit = index.search("walrus")[0]
    start, end = hit.section_lines
    lines = vault.read("long.md").raw.splitlines()
    assert any("walrus" in line for line in lines[start - 1 : end])
    assert end - start < 100


# --- semantic search ----------------------------------------------------------------------------


class ConceptEmbedder:
    """Maps texts about animals and about planes to different directions."""

    model_id = "test:concepts"

    def __init__(self) -> None:
        self.embedded: list[str] = []

    def _vector(self, text: str) -> list[float]:
        low = text.lower()
        animal = any(w in low for w in ("walrus", "seal", "mammal"))
        plane = any(w in low for w in ("jet", "aircraft"))
        return [1.0 if animal else 0.1, 1.0 if plane else 0.1, 0.3]

    def embed_documents(self, texts):
        self.embedded += texts
        return [self._vector(t) for t in texts]

    def embed_query(self, text):
        return self._vector(text)


@pytest.fixture()
def semantic(vault) -> SearchIndex:
    index = SearchIndex(vault, embedder=ConceptEmbedder())
    for i in range(15):
        _add(vault, f"misc/{i}.md", title=f"Misc {i}", body="Gardening and cooking.")
    _add(
        vault,
        "sea/ice.md",
        title="Ice",
        body="Intro.\n\n## Weather\n\nCold.\n\n## Residents\n\nThe walrus lives here.",
    )
    return index


def test_semantic_match_finds_the_right_section(semantic):
    hit = semantic.search("mammal")[0]
    assert hit.path == "sea/ice.md"
    assert hit.section_breadcrumb.endswith("Residents")


def test_unrelated_query_returns_nothing_even_with_embeddings(semantic):
    assert semantic.search("quarterly tax filing") == []


def test_sections_are_embedded_with_their_context(semantic):
    semantic.sync()
    text = next(t for t in semantic.embedder.embedded if "The walrus lives" in t)
    assert text.startswith("sea/ice.md | Ice | ")
    assert "§ Residents" in text


def test_only_changed_sections_are_embedded_again(vault, semantic):
    semantic.sync()
    semantic.embedder.embedded.clear()
    doc = vault.read("sea/ice.md")
    vault.update("sea/ice.md", body=doc.body.replace("Cold.", "Very cold."))
    semantic.sync()
    assert len(semantic.embedder.embedded) == 1
    assert "Very cold." in semantic.embedder.embedded[0]


def test_unreachable_model_falls_back_to_keywords(vault):
    class Offline(ConceptEmbedder):
        def embed_documents(self, texts):
            return None

        def embed_query(self, text):
            return None

    _add(vault, "a.md", body="walrus")
    assert _paths(SearchIndex(vault, embedder=Offline()), "walrus") == ["a.md"]


@pytest.mark.parametrize(
    ("model", "query", "document"),
    [
        ("nomic-embed-text:latest", "search_query: ", "search_document: "),
        ("BAAI/bge-small-en-v1.5", "Represent this sentence for searching relevant passages: ", ""),
        ("intfloat/multilingual-e5-small", "query: ", "passage: "),
        ("snowflake-arctic-embed2", "query: ", ""),
        ("some-unknown-model", "", ""),
    ],
)
def test_model_prompts(model, query, document):
    assert prompts_for(model) == (query, document)


# --- lifecycle ----------------------------------------------------------------------------------


def _chain(vault) -> None:
    _add(vault, "v1.md", title="Walrus guide one", body="walrus blubber")
    _add(vault, "v2.md", title="Walrus guide two", relations=[Relation(target="v1.md", type="supersedes")])
    _add(vault, "v3.md", title="Walrus guide three", relations=[Relation(target="v2.md", type="supersedes")])


def test_only_the_newest_note_of_a_chain_is_returned(vault, index):
    _chain(vault)
    assert _paths(index, "walrus guide") == ["v3.md"]
    # Matches only the oldest text, but the current note is the useful answer
    assert _paths(index, "blubber") == ["v3.md"]


def test_superseded_notes_on_request(vault, index):
    _chain(vault)
    hits = {h.path: h for h in index.search("walrus guide", include_superseded=True)}
    assert set(hits) == {"v1.md", "v2.md", "v3.md"}
    assert hits["v1.md"].superseded_by == "v3.md"
    assert hits["v3.md"].superseded_by is None


def test_a_note_stays_visible_if_its_replacement_is_not(vault, index):
    _add(vault, "old.md", body="walrus")
    _add(
        vault,
        "new.md",
        body="walrus",
        scope="project",
        origin=Origin(repo="github.com/x/other"),
        relations=[Relation(target="old.md", type="supersedes")],
    )
    ws = WorkspaceIdentity(cwd="/w", repo="github.com/x/mine")
    assert _paths(index, "walrus", workspace=ws) == ["old.md"]


def test_supersession_cycles_hide_nothing(vault, index):
    _add(vault, "a.md", body="walrus", relations=[Relation(target="b.md", type="supersedes")])
    _add(vault, "b.md", body="walrus", relations=[Relation(target="a.md", type="supersedes")])
    assert set(_paths(index, "walrus")) == {"a.md", "b.md"}
    codes = {i.code for i in VaultLinter(vault).run()}
    assert "SUPERSESSION_CYCLE" in codes


def test_status_and_validity_control_visibility(vault, index):
    today = date.today()
    past, future = str(today - timedelta(days=3)), str(today + timedelta(days=3))
    _add(vault, "current.md", body="walrus", valid_from=past, valid_until=future)
    _add(vault, "last-day.md", body="walrus", valid_until=str(today))
    _add(vault, "expired.md", body="walrus", valid_until=past)
    _add(vault, "upcoming.md", body="walrus", valid_from=future)
    _add(vault, "retracted.md", body="walrus", status="retracted")
    _add(vault, "archived.md", body="walrus", status="archived")
    assert set(_paths(index, "walrus")) == {"current.md", "last-day.md"}
    assert len(_paths(index, "walrus", include_superseded=True)) == 6


def test_lifecycle_fields_survive_a_round_trip():
    raw = (
        "---\ntitle: T\nstatus: archived\nvalid_from: 2026-01-02\nvalid_until: '2026-03-04'\n---\n\nx\n"
    )
    doc = parse_markdown("a.md", raw)
    assert (doc.status, doc.valid_from, doc.valid_until) == ("archived", "2026-01-02", "2026-03-04")
    again = parse_markdown("a.md", serialize_markdown(doc))
    assert (again.status, again.valid_from) == ("archived", "2026-01-02")
    assert "status" not in serialize_markdown(parse_markdown("a.md", "---\ntitle: T\n---\nx"))


def _frontmatter_problems(vault):
    return [i.message for i in VaultLinter(vault).run() if i.code == "MALFORMED_FRONTMATTER"]


def test_own_status_values_are_kept_without_complaint(vault, index):
    path = vault.root / "a.md"
    path.write_text("---\ntitle: T\nstatus: evergreen\n---\nwalrus\n", encoding="utf-8")
    assert _paths(index, "walrus") == ["a.md"]
    vault.update("a.md", summary="s")
    assert "status: evergreen" in path.read_text(encoding="utf-8")
    assert _frontmatter_problems(vault) == []

    vault.update("a.md", status="archived")
    text = path.read_text(encoding="utf-8")
    assert "status: archived" in text
    assert "evergreen" not in text


def test_misspelled_status_and_invalid_date_are_kept_and_reported(vault, index):
    path = vault.root / "a.md"
    path.write_text(
        "---\ntitle: T\nstatus: superceded\nvalid_until: soon\n---\nwalrus\n", encoding="utf-8"
    )
    assert _paths(index, "walrus") == ["a.md"]
    vault.update("a.md", summary="s")
    text = path.read_text(encoding="utf-8")
    assert "status: superceded" in text
    assert "valid_until: soon" in text
    assert len(_frontmatter_problems(vault)) == 2


@pytest.mark.parametrize("others", [0, 1, 5])
def test_partial_matches_are_found_in_small_vaults(vault, index, others):
    _add(vault, "a.md", title="Deploy", body="canary steps")
    for i in range(others):
        _add(vault, f"other-{i}.md", title=f"Topic {i}", body="unrelated")
    assert _paths(index, "deploy runbook") == ["a.md"]


@pytest.mark.parametrize("problem", ["superseded", "retracted", "contradicted", "downvoted"])
def test_notes_that_depend_on_outdated_notes_are_flagged(vault, index, problem):
    _add(vault, "base.md")
    _add(vault, "app.md", relations=[Relation(target="base.md", type="depends_on")])
    assert not [i for i in VaultLinter(vault).run() if i.code == "STALE_DEPENDENCY"]
    if problem == "superseded":
        _add(vault, "new.md", relations=[Relation(target="base.md", type="supersedes")])
    elif problem == "retracted":
        vault.update("base.md", status="retracted")
    elif problem == "contradicted":
        _add(vault, "new.md", relations=[Relation(target="base.md", type="contradicts")])
    else:
        from kovara.voting import VoteStore

        for name in ("codex", "cursor"):
            VoteStore(vault, index).vote("base.md", "down", reason="wrong", by=name)
    issues = [i for i in VaultLinter(vault).run() if i.code == "STALE_DEPENDENCY"]
    assert [(i.path, i.details["target"]) for i in issues] == [("app.md", "base.md")]


# --- command line and MCP -----------------------------------------------------------------------


@pytest.fixture()
def run_cli(vault, monkeypatch):
    monkeypatch.setenv("KOVARA_HOME", str(vault.config.home))

    def run(*args: str):
        return CliRunner().invoke(app, [*args, "--json"])

    return run


def test_cli_sets_clears_and_searches_lifecycle_fields(vault, run_cli):
    added = run_cli("add", "a", "--content", "walrus", "--valid-until", "2020-01-02", "--no-origin")
    assert json.loads(added.stdout)["valid_until"] == "2020-01-02"
    assert json.loads(run_cli("search", "walrus").stdout) == []
    (hit,) = json.loads(run_cli("search", "walrus", "--include-superseded").stdout)
    assert hit["inactive"] == "expired on 2020-01-02"

    run_cli("update", "a", "--valid-until", "", "--status", "archived")
    doc = vault.read("a.md")
    assert (doc.valid_until, doc.status) == (None, "archived")

    failed = run_cli("update", "a", "--valid-from", "next week")
    assert failed.exit_code == 1
    assert "YYYY-MM-DD" in failed.output


def test_cli_reindex_embeds_everything(vault, monkeypatch, run_cli):
    seen = []
    monkeypatch.setattr(
        SearchIndex,
        "sync",
        lambda self, **kw: (
            seen.append(kw) or {"total": 0, "indexed": 0, "removed": 0, "embedded": 0}
        ),
    )
    assert run_cli("reindex").exit_code == 0
    assert seen == [{"force": False, "embed_seconds": None}]


async def _call(vault, tool: str, **arguments) -> str:
    server = create_mcp_server(vault.config)
    result = await server.call_tool(tool, arguments)
    content = result.content if hasattr(result, "content") else result[0]
    return content[0].text


async def test_mcp_search_shows_outdated_notes_only_on_request(vault, tmp_path):
    _add(vault, "a.md", body="walrus", status="archived")
    cwd = str(tmp_path)
    assert "No matching" in await _call(vault, "search_kb", query="walrus", cwd=cwd)
    text = await _call(vault, "search_kb", query="walrus", cwd=cwd, include_superseded=True)
    assert "`a.md`" in text
    assert "archived" in text


async def test_mcp_read_warns_about_outdated_notes_and_dependencies(vault):
    _add(vault, "old.md", valid_until="2020-01-02")
    _add(vault, "mid.md", relations=[Relation(target="old.md", type="supersedes")])
    _add(vault, "new.md", relations=[Relation(target="mid.md", type="supersedes")])
    _add(vault, "gone.md", status="retracted")
    _add(
        vault,
        "app.md",
        relations=[
            Relation(target="mid.md", type="depends_on"),
            Relation(target="gone.md", type="depends_on"),
        ],
    )
    text = await _call(vault, "read_kb", path="app.md")
    assert "Depends on mid.md, which is superseded by new.md" in text
    assert "Depends on gone.md, which is retracted" in text
    old = await _call(vault, "read_kb", path="old.md")
    assert "expired on 2020-01-02" in old
    assert "Superseded by: new.md" in old  # the newest note, not the one in between
    assert "[!WARNING]" not in await _call(vault, "read_kb", path="new.md")
