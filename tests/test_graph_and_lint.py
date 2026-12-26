"""Tests for VaultLinter health checks."""

from __future__ import annotations

from kovara.lint import VaultLinter
from kovara.models import Origin, Relation
from kovara.vault import Vault
from kovara.voting import VoteStore


def test_linter_detects_all_major_health_issues(vault: Vault):
    vault.create(
        "guides/old-auth",
        title="Auth Guide",
        summary="Legacy session cookies",
        body="Use [[guides/does-not-exist]] for details.",
    )
    vault.create(
        "guides/new-auth",
        title="Auth Guide",  # duplicate title
        summary="JWT + refresh tokens",
        body="Modern auth approach.",
        relations=[
            Relation(target="guides/old-auth.md", type="supersedes"),
            Relation(target="guides/old-auth.md", type="contradicts", note="Different token flow"),
        ],
    )
    vault.create(
        "project-notes/unbound",
        title="Unbound Project Note",
        scope="project",
        body="No origin or applies_to.",
    )
    vault.create(
        "project-notes/stale-path",
        title="Moved Non-Git Folder",
        summary="Old path",
        scope="project",
        origin=Origin(path="/path/that/definitely/does/not/exist/12345"),
        body="Stored from a non-git folder that vanished.",
    )
    vault.create(
        "isolated/lone-note",
        title="Lone Orphan Note",
        summary="No links and alone in dir",
        body="Standalone content.",
    )

    votes = VoteStore(vault)
    votes.vote("guides/old-auth.md", "down", reason="Broken flow", by="claude-code")
    votes.vote("guides/old-auth.md", "down", reason="Replaced by JWT", by="codex")

    # Also create an empty directory
    (vault.root / "abandoned-topic").mkdir(parents=True, exist_ok=True)

    issues = VaultLinter(vault, votes).run()
    codes = {i.code for i in issues}

    assert "BROKEN_LINK" in codes
    assert "NEEDS_REVIEW" in codes
    assert "CONTRADICTION" in codes
    assert "SUPERSEDED_ACTIVE" in codes
    assert "UNBOUND_PROJECT_SCOPE" in codes
    assert "STALE_ORIGIN_PATH" in codes
    assert "DUPLICATE_TITLE" in codes
    assert "ORPHAN_DOC" in codes
    assert "EMPTY_DIR" in codes

    review_issue = next(i for i in issues if i.code == "NEEDS_REVIEW")
    assert "Broken flow" in review_issue.details["reasons"]
