"""Tests for clock injection, RecencyConfig, custom_kinds, occurred_at, and Schema v9."""

from __future__ import annotations

import sqlite3
import sys
import types
from datetime import UTC, datetime, timedelta

from kovara import schema
from kovara.config import EmbeddingConfig, KovaraConfig, RecencyConfig, RerankerConfig
from kovara.embeddings import build_embedding_provider
from kovara.index import SearchIndex
from kovara.lifecycle import (
    days_overdue,
    days_since_check,
    inactive_reason,
    is_stale,
    outdated_notes,
    recency_multiplier,
)
from kovara.markdown import parse_markdown, serialize_markdown
from kovara.models import BUILTIN_KINDS, KnowledgeDoc, Relation, VoteEvent
from kovara.reranking import build_reranker
from kovara.usage import UsageLog
from kovara.vault import Vault
from kovara.vote_state import judge, remaining_weight

FIXED_NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)


def test_custom_kinds_preserve_strict_default_and_allow_configured_kinds(tmp_path):
    default_doc = parse_markdown("a.md", "---\ntitle: A\nkind: person\n---\nBody\n")
    assert default_doc.kind is None
    assert default_doc.extra_frontmatter["kind"] == "person"

    cfg = KovaraConfig.load(home=tmp_path / "k", vault_dir=tmp_path / "v")
    cfg.custom_kinds = ("person", "episode", "identity")
    vault = Vault(cfg, now=lambda: FIXED_NOW)
    created = vault.create(
        "people/chris.md",
        title="Chris",
        body="Best friend",
        kind="person",
        occurred_at="2026-06-10T10:00:00Z",
        extra_frontmatter={"participants": ["chris"], "private": True, "evidence_refs": ["e:1"]},
    )
    assert created.kind == "person"
    assert created.occurred_at == "2026-06-10T10:00:00Z"
    assert created.created_at == "2026-06-15T12:00:00Z"
    assert created.extra_frontmatter["participants"] == ["chris"]

    index = SearchIndex(vault, cfg, now=lambda: FIXED_NOW)
    index.sync(embed_seconds=0)
    listed = index.list_notes()
    assert len(listed) == 1
    assert listed[0].kind == "person"
    assert listed[0].occurred_at == "2026-06-10T10:00:00Z"
    assert listed[0].extra_frontmatter["private"] is True


def test_as_of_supports_subday_timestamps_and_clock_usage(tmp_path):
    cfg = KovaraConfig.load(home=tmp_path / "k", vault_dir=tmp_path / "v")
    vault = Vault(cfg, now=lambda: FIXED_NOW)
    doc = vault.create("a.md", title="Morning", body="x", valid_from="2026-06-15T14:00:00Z")
    assert inactive_reason(doc, as_of=datetime(2026, 6, 15, 12, 0, tzinfo=UTC)) is not None
    assert inactive_reason(doc, as_of=datetime(2026, 6, 15, 15, 0, tzinfo=UTC)) is None

    index = SearchIndex(vault, cfg, now=lambda: FIXED_NOW)
    index.sync(embed_seconds=0)
    usage = UsageLog(cfg, now=lambda: FIXED_NOW)
    usage.record("opened", ["a.md", "a.md"])
    assert usage.opened_totals(30, as_of=FIXED_NOW) == {"a.md": 2}


def test_config_loads_recency_taxonomy_and_cache_dirs(tmp_path):
    home = tmp_path / "k"
    home.mkdir()
    emb_cache = tmp_path / "emb-cache"
    rerank_cache = tmp_path / "rerank-cache"
    (home / "config.toml").write_text(
        f"""
[embeddings]
cache_dir = "{emb_cache}"

[reranker]
cache_dir = "{rerank_cache}"

[taxonomy]
custom_kinds = ["person", "Episode", "person"]

[recency]
mode = "decay"
default_half_life_days = 45.0
floor = 0.3
pinned_exempt = false
anchor = "occurred"
event_time_kinds = ["episode", "note"]
kind_half_lives = {{ episode = 30.0, identity = 365.0 }}
reinforcement_alpha = 0.5
reinforcement_window_days = 180
""",
        encoding="utf-8",
    )

    cfg = KovaraConfig.load(home=home, vault_dir=tmp_path / "v")
    assert cfg.embeddings.cache_dir == emb_cache.resolve()
    assert cfg.reranker.cache_dir == rerank_cache.resolve()
    assert cfg.custom_kinds == ("person", "episode")
    assert cfg.recency == RecencyConfig(
        mode="decay",
        default_half_life_days=45.0,
        floor=0.3,
        pinned_exempt=False,
        anchor="occurred",
        event_time_kinds=("episode", "note"),
        kind_half_lives={"episode": 30.0, "identity": 365.0},
        reinforcement_alpha=0.5,
        reinforcement_window_days=180,
    )

    default_cfg = KovaraConfig.load(home=tmp_path / "default_k", vault_dir=tmp_path / "default_v")
    assert default_cfg.embeddings.cache_dir is None
    assert default_cfg.reranker.cache_dir is None
    assert default_cfg.custom_kinds == ()
    assert default_cfg.recency == RecencyConfig()


def test_parse_serialize_occurred_at_and_iso_validity_round_trip():
    raw = (
        "---\n"
        "title: Event\n"
        "kind: episode\n"
        "valid_from: 2026-06-15T14:00:00Z\n"
        "valid_until: '2026-06-15T18:30:00+02:00'\n"
        "occurred_at: '2026-06-10T10:00:00Z'\n"
        "---\n\n"
        "Happened.\n"
    )
    doc = parse_markdown("events/1.md", raw, allowed_kinds=(*BUILTIN_KINDS, "episode"))
    assert doc.kind == "episode"
    assert doc.valid_from == "2026-06-15T14:00:00Z"
    assert doc.valid_until == "2026-06-15T16:30:00Z"
    assert doc.occurred_at == "2026-06-10T10:00:00Z"
    assert "occurred_at" not in doc.extra_frontmatter

    reparsed = parse_markdown(
        "events/1.md",
        serialize_markdown(doc),
        allowed_kinds=(*BUILTIN_KINDS, "episode"),
    )
    assert reparsed.valid_from == "2026-06-15T14:00:00Z"
    assert reparsed.valid_until == "2026-06-15T16:30:00Z"
    assert reparsed.occurred_at == "2026-06-10T10:00:00Z"


def test_lifecycle_and_vote_state_respect_explicit_as_of_and_at():
    doc = KnowledgeDoc(
        path="a.md",
        title="Timed",
        verified_at="2026-05-01T12:00:00Z",
        valid_until="2026-06-15T10:00:00Z",
    )
    assert inactive_reason(doc, as_of=datetime(2026, 6, 15, 9, 0, tzinfo=UTC)) is None
    assert inactive_reason(doc, as_of=datetime(2026, 6, 15, 11, 0, tzinfo=UTC)) is not None
    assert days_since_check(doc, as_of=FIXED_NOW) == 45.0
    assert days_overdue(doc, 30, as_of=FIXED_NOW) == 15.0
    assert is_stale(doc, 30, as_of=FIXED_NOW) is True
    assert is_stale(doc, 60, as_of=FIXED_NOW) is False
    assert "a.md" in outdated_notes([doc], [], {"a.md"}.__contains__, as_of=FIXED_NOW)

    since = FIXED_NOW - timedelta(days=180)
    assert abs(remaining_weight(since, "procedure", at=FIXED_NOW) - 0.5) < 1e-6
    verdict = judge(
        KnowledgeDoc(path="a.md", title="Vote"),
        "hash1",
        [VoteEvent(timestamp=since.isoformat(), path="a.md", direction="up", content="hash1")],
        at=FIXED_NOW,
    )
    assert abs(verdict.recent_up - 0.5) < 1e-6


def test_vault_update_schema_v9_extra_fts_text_and_usage_window(tmp_path):
    cfg = KovaraConfig.load(home=tmp_path / "k", vault_dir=tmp_path / "v")
    cfg.custom_kinds = ("episode",)
    vault = Vault(cfg, now=lambda: FIXED_NOW)
    vault.create(
        "e1.md",
        title="Coffee chat",
        body="Talked about hiking.",
        kind="episode",
        occurred_at="2026-06-01T09:00:00Z",
        extra_frontmatter={"participants": ["alex"]},
    )
    updated = vault.update(
        "e1.md",
        valid_until="2026-06-20T18:00:00Z",
        occurred_at="2026-06-02T09:00:00Z",
        extra_frontmatter={"location": "berkeley"},
    )
    assert updated.valid_until == "2026-06-20T18:00:00Z"
    assert updated.occurred_at == "2026-06-02T09:00:00Z"
    assert updated.extra_frontmatter == {"participants": ["alex"], "location": "berkeley"}

    cleared = vault.update("e1.md", occurred_at="")
    assert cleared.occurred_at is None
    vault.update("e1.md", occurred_at="2026-06-02T09:00:00Z")

    index = SearchIndex(
        vault,
        cfg,
        now=lambda: FIXED_NOW,
        extra_fts_text=lambda doc: " ".join(doc.extra_frontmatter.get("participants", [])),
    )
    index.sync(embed_seconds=0)
    assert schema.SCHEMA_VERSION == "9"
    with sqlite3.connect(cfg.db_path) as conn:
        version = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0]
        assert version == "9"
        indexes = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
        }
        assert "idx_docs_occurred" in indexes
        matched = conn.execute(
            "SELECT path FROM docs_fts WHERE docs_fts MATCH 'alex'"
        ).fetchall()
        assert [r[0] for r in matched] == ["e1.md"]

    early_usage = UsageLog(cfg, now=lambda: FIXED_NOW - timedelta(days=40))
    early_usage.record("opened", ["e1.md"])
    now_usage = UsageLog(cfg, now=lambda: FIXED_NOW)
    now_usage.record("found", ["e1.md"])
    now_usage.record("opened", ["e1.md"])
    future_usage = UsageLog(cfg, now=lambda: FIXED_NOW + timedelta(days=2))
    future_usage.record("opened", ["e1.md"])

    assert now_usage.opened_totals(30, as_of=FIXED_NOW) == {"e1.md": 1}


def test_naive_datetime_clock_is_normalized_to_utc(tmp_path):
    naive_now = datetime(2026, 6, 15, 12, 0)
    since = FIXED_NOW - timedelta(days=180)
    assert abs(remaining_weight(since, "procedure", at=naive_now) - 0.5) < 1e-6

    verdict = judge(
        KnowledgeDoc(path="a.md", title="Vote"),
        "hash1",
        [VoteEvent(timestamp=since.isoformat(), path="a.md", direction="up", content="hash1")],
        at=naive_now,
    )
    assert abs(verdict.recent_up - 0.5) < 1e-6

    cfg = KovaraConfig.load(home=tmp_path / "k", vault_dir=tmp_path / "v")
    vault = Vault(cfg, now=lambda: naive_now)
    vault.create("a.md", title="A", body="First.")
    vault.create("b.md", title="B", body="Second.")
    merged = vault.merge("a.md", "b.md")
    assert merged.doc.path == "b.md"
    assert merged.doc.updated_at == "2026-06-15T12:00:00Z"


def test_decay_recency_prefers_recent_episode_without_losing_old_one(tmp_path):
    cfg = KovaraConfig.load(home=tmp_path / "k", vault_dir=tmp_path / "v")
    cfg.custom_kinds = ("episode", "identity")
    cfg.recency = RecencyConfig(
        mode="decay",
        default_half_life_days=90.0,
        floor=0.45,
        kind_half_lives={"episode": 45.0, "identity": 730.0},
    )
    vault = Vault(cfg, now=lambda: FIXED_NOW)
    vault.create(
        "episodes/old.md",
        title="Munich trip",
        body="Visited Munich for work.",
        kind="episode",
        occurred_at="2024-01-01T10:00:00Z",
    )
    vault.create(
        "episodes/new.md",
        title="Munich trip",
        body="Visited Munich for work.",
        kind="episode",
        occurred_at="2026-06-12T10:00:00Z",
    )
    vault.create(
        "episodes/unique-old.md",
        title="Alpine hike",
        body="Climbed Zugspitze in snow.",
        kind="episode",
        occurred_at="2023-02-01T10:00:00Z",
    )

    index = SearchIndex(vault, cfg, now=lambda: FIXED_NOW)
    hits = index.search("Munich trip")
    assert [h.path for h in hits] == ["episodes/new.md", "episodes/old.md"]
    assert hits[0].score > hits[1].score * 1.5
    assert hits[0].occurred_at == "2026-06-12T10:00:00Z"

    # Old unique memory is never lost when queried directly
    old_hits = index.search("Zugspitze snow")
    assert [h.path for h in old_hits] == ["episodes/unique-old.md"]
    assert old_hits[0].occurred_at == "2023-02-01T10:00:00Z"


def test_act_r_opened_usage_extends_effective_half_life(tmp_path):
    cfg = KovaraConfig.load(home=tmp_path / "k", vault_dir=tmp_path / "v")
    cfg.custom_kinds = ("episode",)
    cfg.recency = RecencyConfig(
        mode="decay", kind_half_lives={"episode": 30.0}, reinforcement_alpha=0.5
    )
    vault = Vault(cfg, now=lambda: FIXED_NOW)
    vault.create(
        "episodes/a.md",
        title="Coffee spot",
        body="Espresso bar near station",
        kind="episode",
        occurred_at="2026-04-01T10:00:00Z",
    )
    vault.create(
        "episodes/b.md",
        title="Coffee spot",
        body="Espresso bar near station",
        kind="episode",
        occurred_at="2026-04-01T10:00:00Z",
    )
    usage = UsageLog(cfg, now=lambda: FIXED_NOW)
    index = SearchIndex(vault, cfg, now=lambda: FIXED_NOW, usage=usage)
    index.sync(embed_seconds=0)
    for _ in range(10):
        usage.record("opened", ["episodes/b.md"])
    hits = index.search("Espresso bar station")
    assert hits[0].path == "episodes/b.md"
    assert hits[0].score > hits[1].score


def test_doc_filter_blocks_private_notes_even_through_ppr_graph_links(tmp_path):
    """Review Focus #1: private note linked from public note must never leak via PPR."""
    cfg = KovaraConfig.load(home=tmp_path / "k", vault_dir=tmp_path / "v")
    vault = Vault(cfg, now=lambda: FIXED_NOW)
    vault.create(
        "secret.md",
        title="Alice secret",
        body="Private secret about Alice",
        extra_frontmatter={"private": True, "participants": ["alice"]},
    )
    vault.create(
        "public.md",
        title="Team lunch",
        body="Shared lunch plans",
        relations=[Relation(target="secret.md", type="related")],
    )
    vault.create(
        "other-public.md",
        title="Bridge check",
        body="Unrelated bridge note",
        relations=[Relation(target="secret.md", type="related")],
    )
    vault.create(
        "old-public.md",
        title="Old policy",
        body="Replaced policy text",
    )
    vault.update(
        "secret.md",
        relations=[
            Relation(target="old-public.md", type="supersedes"),
            Relation(target="public.md", type="contradicts"),
        ],
    )
    index = SearchIndex(vault, cfg, now=lambda: FIXED_NOW)

    bob_hits = index.search(
        "Team lunch",
        doc_filter=lambda d: (
            not d.extra_frontmatter.get("private")
            or "bob" in d.extra_frontmatter.get("participants", [])
        ),
    )
    assert [h.path for h in bob_hits] == ["public.md"]
    assert bob_hits[0].contradicted_by == []

    # Private replacement must not leak when searching the superseded public note
    old_hits = index.search(
        "Old policy",
        doc_filter=lambda d: (
            not d.extra_frontmatter.get("private")
            or "bob" in d.extra_frontmatter.get("participants", [])
        ),
    )
    assert [h.path for h in old_hits] == ["old-public.md"]
    assert old_hits[0].superseded_by is None

    # Direct BM25 match on the private note must also be excluded
    assert (
        index.search(
            "Alice secret",
            doc_filter=lambda d: (
                not d.extra_frontmatter.get("private")
                or "bob" in d.extra_frontmatter.get("participants", [])
            ),
        )
        == []
    )


def test_sort_recent_and_as_of_excludes_future_notes(tmp_path):
    cfg = KovaraConfig.load(home=tmp_path / "k", vault_dir=tmp_path / "v")
    vault = Vault(cfg, now=lambda: FIXED_NOW)
    vault.create(
        "a.md",
        title="Earlier",
        body="x",
        valid_from="2026-05-01T00:00:00Z",
        occurred_at="2026-05-01T00:00:00Z",
    )
    vault.create(
        "b.md",
        title="Recent",
        body="y",
        valid_from="2026-06-10T00:00:00Z",
        occurred_at="2026-06-10T00:00:00Z",
    )
    vault.create(
        "c.md",
        title="Future",
        body="z",
        valid_from="2026-07-01T00:00:00Z",
        occurred_at="2026-07-01T00:00:00Z",
    )
    index = SearchIndex(vault, cfg, now=lambda: FIXED_NOW)
    hits = index.search("", sort="recent", as_of=FIXED_NOW)
    assert [h.path for h in hits] == ["b.md", "a.md"]


def test_sort_recent_uses_parsed_timestamps_across_offsets_and_subday_as_of(tmp_path):
    cfg = KovaraConfig.load(home=tmp_path / "k", vault_dir=tmp_path / "v")
    vault = Vault(cfg, now=lambda: FIXED_NOW)
    # 11:00+02:00 is 09:00Z (earlier than 10:00Z even though raw string '2026-06-10T11:00' > '10:00')
    vault.create(
        "early_offset.md", title="Early", body="x", occurred_at="2026-06-10T11:00:00+02:00"
    )
    vault.create("later_utc.md", title="Later", body="y", occurred_at="2026-06-10T10:00:00Z")
    vault.create(
        "same_day_future.md",
        title="Same day future",
        body="z",
        valid_from="2026-06-15T14:00:00Z",
        occurred_at="2026-06-15T14:00:00Z",
    )
    vault.create(
        "same_day_expired.md",
        title="Same day expired",
        body="w",
        valid_until="2026-06-15T10:00:00Z",
        occurred_at="2026-06-09T10:00:00Z",
    )
    index = SearchIndex(vault, cfg, now=lambda: FIXED_NOW)
    hits = index.search("", sort="recent", as_of=FIXED_NOW)
    assert [h.path for h in hits] == ["later_utc.md", "early_offset.md"]


def test_recency_multiplier_modes_anchors_and_edge_clamping():
    doc = KnowledgeDoc(
        path="ep.md",
        title="Trip",
        kind="episode",
        pinned=True,
        occurred_at="2026-05-16T12:00:00Z",  # 30 days before FIXED_NOW
        verified_at="2026-06-15T12:00:00Z",
    )
    grace = RecencyConfig(mode="grace")
    assert recency_multiplier(doc, grace, grace_days=90, as_of=FIXED_NOW) == 1.0

    # Pinned exemption
    decay_exempt = RecencyConfig(
        mode="decay", default_half_life_days=30.0, floor=0.4, pinned_exempt=True
    )
    assert recency_multiplier(doc, decay_exempt, grace_days=90, as_of=FIXED_NOW) == 1.0

    # Half-life decay with event_time_kinds taking precedence over anchor='latest'
    decay_event = RecencyConfig(
        mode="decay",
        default_half_life_days=30.0,
        floor=0.4,
        pinned_exempt=False,
        anchor="latest",
        event_time_kinds=("episode",),
    )
    val = recency_multiplier(doc, decay_event, grace_days=90, as_of=datetime(2026, 6, 15, 12, 0))
    assert abs(val - 0.7) < 1e-6  # 0.4 + 0.6 * 0.5^(30/30)

    # anchor='verified' uses verified_at (0 days elapsed)
    non_event = doc.model_copy(update={"kind": "reference", "pinned": False})
    decay_verified = RecencyConfig(
        mode="decay", default_half_life_days=30.0, floor=0.4, anchor="verified"
    )
    assert recency_multiplier(non_event, decay_verified, grace_days=90, as_of=FIXED_NOW) == 1.0

    # anchor='occurred' uses occurred_at even for non-event kinds
    decay_occurred = RecencyConfig(
        mode="decay", default_half_life_days=30.0, floor=0.4, anchor="occurred"
    )
    assert (
        abs(recency_multiplier(non_event, decay_occurred, grace_days=90, as_of=FIXED_NOW) - 0.7)
        < 1e-6
    )

    # Edge clamping: half_life <= 0, floor outside [0, 1], negative opened_count
    clamped = RecencyConfig(
        mode="decay",
        default_half_life_days=0.0,
        floor=1.5,
        pinned_exempt=False,
        anchor="occurred",
    )
    assert (
        recency_multiplier(non_event, clamped, grace_days=90, as_of=FIXED_NOW, opened_count=-5)
        == 1.0
    )
    clamped_low = RecencyConfig(
        mode="decay",
        default_half_life_days=-10.0,
        floor=-0.5,
        pinned_exempt=False,
        anchor="occurred",
    )
    assert recency_multiplier(non_event, clamped_low, grace_days=90, as_of=FIXED_NOW) == 0.0


def test_search_kinds_and_score_multiplier(tmp_path):
    cfg = KovaraConfig.load(home=tmp_path / "k", vault_dir=tmp_path / "v")
    cfg.custom_kinds = ("episode", "identity", "person")
    vault = Vault(cfg, now=lambda: FIXED_NOW)
    vault.create("e.md", title="Shared note", body="alpha beta", kind="episode")
    vault.create("i.md", title="Shared note", body="alpha beta", kind="identity")
    vault.create("p.md", title="Shared note", body="alpha beta", kind="person")
    index = SearchIndex(vault, cfg, now=lambda: FIXED_NOW)

    hits = index.search("alpha beta", kinds=("episode", "identity"))
    assert {h.path for h in hits} == {"e.md", "i.md"}
    assert index.search("alpha beta", kinds=()) == []

    boosted = index.search(
        "alpha beta",
        kinds=("episode", "identity"),
        score_multiplier=lambda doc, _score: 2.0 if doc.kind == "identity" else 1.0,
    )
    assert [h.path for h in boosted] == ["i.md", "e.md"]
    assert abs(boosted[0].score - boosted[1].score * 2.0) < 1e-3


def test_fastembed_providers_forward_cache_dir(tmp_path, monkeypatch):
    emb_calls: list[dict] = []
    rerank_calls: list[dict] = []

    fake_fastembed = types.ModuleType("fastembed")

    class FakeTextEmbedding:
        def __init__(self, **kwargs):
            emb_calls.append(kwargs)

        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    fake_fastembed.TextEmbedding = FakeTextEmbedding

    fake_rerank = types.ModuleType("fastembed.rerank")
    fake_ce = types.ModuleType("fastembed.rerank.cross_encoder")

    class FakeTextCrossEncoder:
        def __init__(self, **kwargs):
            rerank_calls.append(kwargs)

        def rerank(self, query, docs):
            return [0.0 for _ in docs]

    fake_ce.TextCrossEncoder = FakeTextCrossEncoder

    monkeypatch.setitem(sys.modules, "fastembed", fake_fastembed)
    monkeypatch.setitem(sys.modules, "fastembed.rerank", fake_rerank)
    monkeypatch.setitem(sys.modules, "fastembed.rerank.cross_encoder", fake_ce)

    emb_cache = tmp_path / "emb-cache"
    rerank_cache = tmp_path / "rerank-cache"

    provider = build_embedding_provider(
        EmbeddingConfig(provider="fastembed", model="BAAI/bge-small-en-v1.5", cache_dir=emb_cache)
    )
    assert provider.embed_query("hello") == [1.0, 0.0]
    assert emb_calls == [{"model_name": "BAAI/bge-small-en-v1.5", "cache_dir": str(emb_cache)}]

    provider_default = build_embedding_provider(
        EmbeddingConfig(provider="fastembed", model="BAAI/bge-small-en-v1.5")
    )
    assert provider_default.embed_query("hello") == [1.0, 0.0]
    assert emb_calls[1] == {"model_name": "BAAI/bge-small-en-v1.5"}

    reranker = build_reranker(
        RerankerConfig(
            provider="fastembed",
            model="Xenova/ms-marco-MiniLM-L-6-v2",
            cache_dir=rerank_cache,
        )
    )
    assert reranker is not None
    assert reranker.relevances("hello", ["world"]) == [0.5]
    assert rerank_calls == [
        {"model_name": "Xenova/ms-marco-MiniLM-L-6-v2", "cache_dir": str(rerank_cache)}
    ]

    reranker_default = build_reranker(
        RerankerConfig(provider="fastembed", model="Xenova/ms-marco-MiniLM-L-6-v2")
    )
    assert reranker_default is not None
    assert reranker_default.relevances("hello", ["world"]) == [0.5]
    assert rerank_calls[1] == {"model_name": "Xenova/ms-marco-MiniLM-L-6-v2"}


def test_offset_validity_bounds_crossing_utc_midnight_with_as_of(tmp_path):
    """Non-normalized offset timestamps crossing UTC midnight must filter accurately."""
    cfg = KovaraConfig.load(home=tmp_path / "k", vault_dir=tmp_path / "v")
    vault = Vault(cfg, now=lambda: FIXED_NOW)
    notes = {
        "vf_plus_now_valid.md": ("valid_from", "2026-06-16T01:00:00+02:00"),  # 2026-06-15T23:00Z
        "vf_minus_not_yet.md": ("valid_from", "2026-06-14T23:00:00-02:00"),  # 2026-06-15T01:00Z
        "vu_minus_still_valid.md": ("valid_until", "2026-06-14T23:00:00-02:00"),  # 2026-06-15T01:00Z
        "vu_plus_expired.md": ("valid_until", "2026-06-16T00:30:00+02:00"),  # 2026-06-15T22:30Z
        "vf_date_tomorrow.md": ("valid_from", "2026-06-16"),
        "vu_date_yesterday.md": ("valid_until", "2026-06-14"),
    }
    for path in notes:
        vault.create(path, title=path, body="offset bound check")

    index = SearchIndex(vault, cfg, now=lambda: FIXED_NOW)
    index.sync(embed_seconds=0)
    # Inject raw un-normalized offset strings into the index rows so SQL coarse bounds are exercised.
    with sqlite3.connect(cfg.db_path) as conn:
        for path, (col, raw_value) in notes.items():
            conn.execute(f"UPDATE docs SET {col} = ? WHERE path = ?", (raw_value, path))
        conn.commit()

    early_as_of = datetime(2026, 6, 15, 0, 30, tzinfo=UTC)
    late_as_of = datetime(2026, 6, 15, 23, 30, tzinfo=UTC)

    for doc_filter in (None, lambda _doc: True):
        early_paths = {
            h.path
            for h in index.search("", as_of=early_as_of, doc_filter=doc_filter, limit=20)
        }
        assert early_paths == {"vu_minus_still_valid.md", "vu_plus_expired.md"}

        late_paths = {
            h.path
            for h in index.search("", as_of=late_as_of, doc_filter=doc_filter, limit=20)
        }
        assert late_paths == {"vf_plus_now_valid.md", "vf_minus_not_yet.md"}
