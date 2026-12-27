"""Tests for SQLite FTS5 ranking, workspace scoping, optional hybrid RRF, and voting."""

from __future__ import annotations

from pathlib import Path

from kovara.index import SearchIndex
from kovara.models import Origin
from kovara.vault import Vault
from kovara.voting import VoteStore
from kovara.workspace import build_origin_from_workspace, detect_workspace
from tests.conftest import init_git_repo


class FakeSemanticEmbedder:
    """Deterministic fake embedder for testing hybrid RRF vector fusion."""

    @property
    def model_id(self) -> str:
        return "fake:unit"

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            low = text.lower()
            # Map conceptual cluster "commit style / changelog / conventional" to dim 0
            # Map "database / sqlite / query" to dim 1
            v0 = 1.0 if any(w in low for w in ("commit", "changelog", "semantic", "style")) else 0.05
            v1 = 1.0 if any(w in low for w in ("sqlite", "database", "query", "fts")) else 0.05
            vectors.append([v0, v1])
        return vectors


def test_search_scoping_prevents_cross_project_leakage(vault: Vault, tmp_path: Path):
    repo_alpha = init_git_repo(tmp_path / "alpha", "git@github.com:org/alpha.git")
    repo_beta = init_git_repo(tmp_path / "beta", "git@github.com:org/beta.git")
    ws_alpha = detect_workspace(repo_alpha)
    ws_beta = detect_workspace(repo_beta)

    vault.create(
        "preferences/python-style",
        title="Python Tooling Preferences",
        summary="Always use uv and pytest for Python projects.",
        scope="global",
        tags=["python", "uv"],
        body="Prefer uv over poetry for all repositories.",
    )
    vault.create(
        "alpha/deploy",
        title="Alpha Deployment Secret Pipeline",
        summary="Deploy alpha via fly.toml",
        scope="project",
        origin=build_origin_from_workspace(ws_alpha),
        body="Alpha deploys using flyctl deploy --config fly.alpha.toml.",
    )
    vault.create(
        "beta/deploy",
        title="Beta Deployment Pipeline",
        summary="Deploy beta via terraform",
        scope="project",
        origin=build_origin_from_workspace(ws_beta),
        body="Beta deploys using terraform apply in infra/beta.",
    )

    index = SearchIndex(vault)

    # Searching from alpha returns alpha deploy, NOT beta deploy
    alpha_hits = index.search("deploy pipeline", cwd=repo_alpha)
    alpha_paths = [h.path for h in alpha_hits]
    assert "alpha/deploy.md" in alpha_paths
    assert "beta/deploy.md" not in alpha_paths

    # Searching from beta with include_all_projects=True finds both, with beta ranked first
    all_hits = index.search("deploy pipeline", cwd=repo_beta, include_all_projects=True)
    assert all_hits[0].path == "beta/deploy.md"
    assert "alpha/deploy.md" in [h.path for h in all_hits]

    # Global preference is visible from beta
    pref_hits = index.search("uv pytest", cwd=repo_beta)
    assert pref_hits[0].path == "preferences/python-style.md"


def test_voting_influences_ranking_and_records_ledger(vault: Vault):
    vault.create(
        "notes/retry-good",
        title="HTTP Retry Backoff Guide",
        summary="Exponential backoff with jitter",
        body="Use exponential backoff with full jitter for HTTP retry loops.",
    )
    vault.create(
        "notes/retry-stale",
        title="HTTP Retry Backoff Legacy",
        summary="Fixed sleep retry",
        body="Use exponential backoff with full jitter for HTTP retry loops.",
    )

    index = SearchIndex(vault)
    votes = VoteStore(vault, index=index)

    votes.vote("notes/retry-good.md", "up", reason="Worked cleanly in prod", by="claude-code")
    votes.vote("notes/retry-good.md", "up", reason="Verified again", by="codex")
    votes.vote("notes/retry-stale.md", "down", reason="Outdated library syntax", by="opencode")
    votes.vote("notes/retry-stale.md", "down", reason="Caused retry storm", by="antigravity")

    hits = index.search("HTTP retry backoff jitter")
    assert len(hits) == 2
    assert hits[0].path == "notes/retry-good.md"
    assert hits[0].score > hits[1].score
    assert hits[1].needs_review is True

    history = votes.history("notes/retry-stale.md")
    assert len(history) == 2
    assert history[0].by == "antigravity"
    assert history[0].reason == "Caused retry storm"


def test_hybrid_rrf_retrieves_conceptual_match_without_exact_keyword(vault: Vault):
    vault.create(
        "preferences/git-conventions",
        title="Semantic Commit Rules",
        summary="Keep commits small and semantic.",
        body="Use feat:, fix:, chore: prefixes on every commit.",
    )
    vault.create(
        "databases/sqlite-queries",
        title="SQLite Query Tuning",
        summary="Indexes and explain query plan",
        body="Inspect EXPLAIN QUERY PLAN before adding composite indexes.",
    )

    index = SearchIndex(vault, embedder=FakeSemanticEmbedder())
    # "changelog" is not in git-conventions text, but vector cluster aligns!
    hits = index.search("changelog", mode="hybrid")
    assert len(hits) >= 1
    assert hits[0].path == "preferences/git-conventions.md"


def test_incremental_sync_detects_direct_external_file_edits(vault: Vault):
    vault.create("tips/shell", title="Shell Tips", body="Use ripgrep for fast searching.")
    index = SearchIndex(vault)
    assert index.search("ripgrep")[0].path == "tips/shell.md"

    # Modify file directly on disk (simulating a human editing in vim/Obsidian)
    fs_path = vault.resolve_fs_path("tips/shell.md")
    raw = fs_path.read_text(encoding="utf-8") + "\nAlso use fd for fast file discovery.\n"
    fs_path.write_text(raw, encoding="utf-8")

    # Next search automatically picks up the external edit
    hits = index.search("fd discovery")
    assert len(hits) == 1
    assert hits[0].path == "tips/shell.md"


def test_project_applies_to_multi_repo(vault: Vault, tmp_path: Path):
    api_repo = init_git_repo(tmp_path / "billing-api", "https://github.com/acme/billing-api.git")
    web_repo = init_git_repo(tmp_path / "billing-web", "https://github.com/acme/billing-web.git")
    unrelated = init_git_repo(tmp_path / "docs-site", "https://github.com/acme/docs-site.git")

    vault.create(
        "billing/webhook-contract",
        title="Billing Webhook Contract",
        scope="project",
        origin=Origin(repo="github.com/acme/billing-api"),
        applies_to=["github.com/acme/billing-api", "github.com/acme/billing-web"],
        body="Webhook payloads include X-Billing-Signature HMAC-SHA256 headers.",
    )

    index = SearchIndex(vault)
    assert len(index.search("webhook signature", cwd=api_repo)) == 1
    assert len(index.search("webhook signature", cwd=web_repo)) == 1
    assert len(index.search("webhook signature", cwd=unrelated)) == 0
