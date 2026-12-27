"""An optional local model that reads the best matches again and reorders them."""

from __future__ import annotations

import json
import sys
import types

import pytest
from typer.testing import CliRunner

from kovara.cli import app
from kovara.config import EmbeddingConfig, KovaraConfig, RerankerConfig
from kovara.embeddings import FastEmbedProvider
from kovara.index import SearchIndex
from kovara.vault import Vault
from kovara.voting import VoteStore


@pytest.fixture()
def model(monkeypatch):
    """A fastembed stand-in: a passage gets the logit of the first known word it contains."""
    fake = types.SimpleNamespace(logits={}, asked=[], loaded=[])

    class TextCrossEncoder:
        def __init__(self, model_name: str) -> None:
            fake.loaded.append(model_name)

        def rerank(self, query: str, documents: list[str]):
            fake.asked.append((query, list(documents)))
            for text in documents:
                yield next((v for word, v in fake.logits.items() if word in text), -8.0)

    module = types.SimpleNamespace(TextCrossEncoder=TextCrossEncoder)
    monkeypatch.setitem(sys.modules, "fastembed", types.SimpleNamespace())
    monkeypatch.setitem(sys.modules, "fastembed.rerank", types.SimpleNamespace(cross_encoder=module))
    monkeypatch.setitem(sys.modules, "fastembed.rerank.cross_encoder", module)
    return fake


@pytest.fixture()
def notes(vault: Vault) -> Vault:
    vault.create("a.md", title="Lease renewal", summary="Lease basics.", body="Alpha text on a lease.")
    vault.create("b.md", title="Deploys", summary="A lease is involved.", body="Bravo text on renewal.")
    return vault


def _index(vault: Vault, provider: str = "fastembed") -> SearchIndex:
    vault.config.reranker = RerankerConfig(provider=provider)
    return SearchIndex(vault)


def _paths(index: SearchIndex, query: str = "lease renewal", **options) -> list[str]:
    return [h.path for h in index.search(query, **options)]


def test_it_is_off_unless_configured(notes, model):
    assert KovaraConfig.load(home=notes.config.home).reranker.provider == "none"
    assert _paths(SearchIndex(notes)) == ["a.md", "b.md"]
    assert not model.loaded


def test_a_clearly_better_answer_moves_up(notes, model):
    model.logits = {"Bravo": 6.0}
    assert _paths(_index(notes)) == ["b.md", "a.md"]
    assert model.loaded == ["Xenova/ms-marco-MiniLM-L-6-v2"]
    query, passages = model.asked[0]
    assert query == "lease renewal"
    assert passages[1].startswith("Deploys. A lease is involved.")


def test_a_small_preference_does_not_displace_the_best_match(notes, model):
    model.logits = {"Alpha": 0.0, "Bravo": 0.4}
    assert _paths(_index(notes)) == ["a.md", "b.md"]


def test_votes_still_count(notes, model):
    votes = VoteStore(notes)
    for by in ("codex", "cursor"):
        votes.vote("b.md", "down", reason="wrong", by=by)
    model.logits = {"Alpha": 1.0, "Bravo": 3.0}
    assert _paths(_index(notes)) == ["a.md", "b.md"]


def test_only_the_best_matches_are_read(vault, model):
    for i in range(30):
        vault.create(f"n{i}.md", title=f"Lease {i}", summary="s", body="word " * 500)
    hits = _index(vault).search("lease", limit=30)
    assert len(hits) == 30
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)
    (_, passages), = model.asked
    assert len(passages) == 20
    assert max(len(p.split()) for p in passages) <= 120


def test_it_is_not_used_where_it_cannot_help(notes, model):
    index = _index(notes)
    index.search("")
    index.search("lease", mode="fts")
    index.search("Bravo")  # one match
    index.find_neighbours(title="Lease renewal")
    index.find_similar(title="Lease renewal")
    assert not model.asked


def test_a_missing_package_is_named_once(notes, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "fastembed", None)
    index = _index(notes)
    assert _paths(index) == _paths(index) == ["a.md", "b.md"]
    out, err = capsys.readouterr()
    assert not out
    assert err.count("reranker") == 1
    assert "`embeddings` extra" in err


def test_models_that_cannot_be_loaded_do_not_break_searches(notes, monkeypatch, capsys):
    def offline(**_):
        raise ValueError("Could not load model from any source.")

    monkeypatch.setitem(sys.modules, "fastembed", types.SimpleNamespace(TextEmbedding=offline))
    notes.config.embeddings = EmbeddingConfig(provider="fastembed")
    index = SearchIndex(notes)
    assert isinstance(index.embedder, FastEmbedProvider)
    assert _paths(index) == _paths(index) == ["a.md", "b.md"]
    assert capsys.readouterr().err.count("Could not load model") == 1


def test_settings_are_read_and_shown(notes, model, monkeypatch):
    home = notes.config.home
    notes.config.config_path.write_text(
        '[reranker]\nprovider = "fastembed"\nmodel = "BAAI/bge-reranker-v2-m3-int8"\n', encoding="utf-8"
    )
    config = KovaraConfig.load(home=home)
    assert (config.reranker.provider, config.reranker.model) == (
        "fastembed",
        "BAAI/bge-reranker-v2-m3-int8",
    )
    monkeypatch.setenv("KOVARA_HOME", str(home))
    info = json.loads(runner.invoke(app, ["info", "--json"]).stdout)
    assert info["reranker"] == {"provider": "fastembed", "model": "BAAI/bge-reranker-v2-m3-int8"}
    monkeypatch.setenv("KOVARA_RERANKER_PROVIDER", "none")
    assert KovaraConfig.load(home=home).reranker.provider == "none"


runner = CliRunner()
