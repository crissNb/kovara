"""Tests for clock injection, RecencyConfig, custom_kinds, occurred_at, and Schema v9."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from kovara import schema
from kovara.config import KovaraConfig, RecencyConfig
from kovara.index import SearchIndex
from kovara.lifecycle import (
    days_overdue,
    days_since_check,
    inactive_reason,
    is_stale,
    outdated_notes,
)
from kovara.markdown import parse_markdown, serialize_markdown
from kovara.models import BUILTIN_KINDS, KnowledgeDoc, VoteEvent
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
