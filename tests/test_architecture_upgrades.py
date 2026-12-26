"""Regression & upgrade tests for architecture audit fixes and enhancements."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from kovara.config import KovaraConfig
from kovara.index import SearchIndex
from kovara.lint import VaultLinter
from kovara.markdown import parse_markdown, rewrite_links_in_body
from kovara.mcp_server import create_mcp_server
from kovara.models import KnowledgeDoc, Origin, Relation
from kovara.vault import Vault
from kovara.voting import VoteStore
from kovara.workspace import detect_workspace, doc_matches_workspace
from tests.conftest import init_git_repo


def _extract_text(result) -> str:
    blocks = result[0] if isinstance(result, tuple) else getattr(result, "content", result)
    return "\n".join(getattr(b, "text", str(b)) for b in blocks)


def test_extra_frontmatter_preserved_and_malformed_votes_safe(vault: Vault):
    raw = """---
title: Custom Obsidian Note
aliases: [obs-note, custom]
author: semi
status: evergreen
votes:
  up: not-a-number
  down: 0
created_at: 2026-01-10T08:00:00Z
---

Ignore embed ![[diagram.png]] and 4-backtick code:

````markdown
```md
[[inside/code-block]]
```
````

Real link: [[databases/target]].
"""
    vault.ensure_root()
    fs_path = vault.resolve_fs_path("notes/obsidian.md")
    fs_path.parent.mkdir(parents=True, exist_ok=True)
    fs_path.write_text(raw, encoding="utf-8")

    doc = vault.read("notes/obsidian.md")
    assert doc.votes.up == 0
    assert doc.extra_frontmatter["aliases"] == ["obs-note", "custom"]
    assert doc.extra_frontmatter["author"] == "semi"
    assert doc.created_at == "2026-01-10T08:00:00Z"
    assert doc.inline_links == ["databases/target.md"]

    # Voting must NOT wipe extra_frontmatter and must NOT corrupt updated_at
    votes = VoteStore(vault)
    before_updated = doc.updated_at
    saved, _ = votes.vote("notes/obsidian.md", "up", reason="Still true")
    assert saved.extra_frontmatter["aliases"] == ["obs-note", "custom"]
    assert saved.extra_frontmatter["status"] == "evergreen"
    assert saved.updated_at == before_updated
    assert saved.verified_at is not None


def test_move_rewrites_outgoing_relative_links_and_preserves_code_and_labels(vault: Vault):
    vault.create("dir-a/sibling", title="Sibling", body="Sibling doc.")
    vault.create(
        "dir-a/mover",
        title="Mover",
        body=(
            "Link with path as label: [./sibling.md](./sibling.md)\n"
            "Code untouched: `[./sibling.md](./sibling.md)` and `[[dir-a/sibling]]`.\n"
        ),
    )

    moved, _ = vault.move("dir-a/mover.md", "dir-b/sub/mover.md")
    assert "[./sibling.md](../../dir-a/sibling.md)" in moved.body
    assert "`[./sibling.md](./sibling.md)`" in moved.body

    # Also verify rewrite_links_in_body doesn't mutate code or display label
    rewritten, changed = rewrite_links_in_body(
        "See [./a.md](./a.md) and `[./a.md](./a.md)`",
        "dir/a.md",
        "other/b.md",
        "dir/doc.md",
    )
    assert changed is True
    assert "[./a.md](../other/b.md)" in rewritten
    assert "`[./a.md](./a.md)`" in rewritten


def test_unicode_fts_and_no_project_scope_starvation(vault: Vault, tmp_path: Path):
    repo_a = init_git_repo(tmp_path / "repo-a", "git@github.com:org/repo-a.git")
    repo_b = init_git_repo(tmp_path / "repo-b", "git@github.com:org/repo-b.git")

    # Non-ASCII Korean knowledge note
    vault.create(
        "guides/deploy-kr",
        title="배포 설정 가이드",
        summary="프로덕션 배포 체크리스트",
        body="배포 전에 마이그레이션을 확인하세요.",
    )
    # Seed 20 unrelated project-b notes matching 'deploy' + 1 repo-a note matching partial term
    ws_b = detect_workspace(repo_b)
    ws_a = detect_workspace(repo_a)
    for i in range(20):
        vault.create(
            f"b/deploy-{i}",
            title=f"Beta Deploy Runbook {i}",
            scope="project",
            origin=Origin(repo=ws_b.repo),
            body="deploy checklist runbook verification steps.",
        )
    vault.create(
        "a/deploy-note",
        title="Alpha Deploy",
        scope="project",
        origin=Origin(repo=ws_a.repo),
        body="Alpha uses custom canary deploy steps.",
    )

    index = SearchIndex(vault)
    kr_hits = index.search("배포 설정")
    assert len(kr_hits) >= 1
    assert kr_hits[0].path == "guides/deploy-kr.md"

    # Searching from repo_a with extra term must NOT starve on repo_b's 20 strict AND matches
    a_hits = index.search("deploy runbook", cwd=repo_a, limit=5)
    assert any(h.path == "a/deploy-note.md" for h in a_hits)
    assert not any(h.path.startswith("b/") for h in a_hits)


def test_workspace_no_ancestor_leak_and_authoritative_applies_to(tmp_path: Path):
    parent = tmp_path / "workspace-parent"
    child = parent / "my-project"
    child.mkdir(parents=True)

    doc_non_git = KnowledgeDoc(
        path="p/local.md",
        title="Local",
        scope="project",
        origin=Origin(path=str(child)),
    )
    # Parent directory (e.g. $HOME / ~/Developer) must NOT match child project note
    ws_parent = detect_workspace(parent)
    ok_parent, _ = doc_matches_workspace(doc_non_git, ws_parent)
    assert ok_parent is False

    # Subdirectory inside child MUST match
    sub = child / "src" / "pkg"
    sub.mkdir(parents=True)
    ok_sub, _ = doc_matches_workspace(doc_non_git, detect_workspace(sub))
    assert ok_sub is True

    # Authoritative applies_to: note authored in repo-a targeting repo-b must NOT match repo-a
    repo_a = init_git_repo(tmp_path / "ra", "git@github.com:org/repo-a.git")
    repo_b = init_git_repo(tmp_path / "rb", "git@github.com:org/repo-b.git")
    doc_targeted = KnowledgeDoc(
        path="cross/for-b.md",
        title="For B only",
        scope="project",
        origin=Origin(repo="github.com/org/repo-a"),
        applies_to=["github.com/org/repo-b"],
    )
    assert doc_matches_workspace(doc_targeted, detect_workspace(repo_a))[0] is False
    assert doc_matches_workspace(doc_targeted, detect_workspace(repo_b))[0] is True


async def test_graph_1hop_boost_supersession_and_progressive_read_kb(
    kovara_config: KovaraConfig,
):
    vault = Vault(kovara_config)
    vault.create(
        "db/wal-locks",
        title="SQLite WAL Locking",
        summary="Always configure busy_timeout with WAL.",
        body="## Setup\n\nSet `PRAGMA busy_timeout=5000`.\n\n## Pitfalls\n\nAvoid long writes.\n",
    )
    vault.create(
        "db/fts5-guide",
        title="SQLite FTS5 Setup",
        summary="Full-text BM25 configuration.",
        relations=[Relation(target="db/wal-locks.md", type="depends_on")],
        body="## Indexing\n\nCreate a virtual FTS5 table using porter unicode61.\n",
    )
    vault.create(
        "db/old-fts",
        title="Old FTS3 Guide",
        summary="Legacy full-text indexing.",
        body="Use FTS3 virtual tables for full-text indexing.",
    )
    vault.add_relation("db/fts5-guide.md", "db/old-fts.md", rel_type="supersedes")

    index = SearchIndex(vault, kovara_config)
    # 1-hop graph boost surfaces db/wal-locks via depends_on even though "porter" isn't in wal-locks!
    hits = index.search("porter unicode61")
    paths = [h.path for h in hits]
    assert paths[0] == "db/fts5-guide.md"
    assert "db/wal-locks.md" in paths
    wal_hit = next(h for h in hits if h.path == "db/wal-locks.md")
    assert wal_hit.match_reason == "graph_1hop"

    # Supersession suppresses old-fts and surfaces warning banner in read_kb
    server = create_mcp_server(kovara_config)
    old_read = _extract_text(await server.call_tool("read_kb", {"path": "old-fts"}))
    assert "Superseded by: db/fts5-guide.md" in old_read
    assert "kovara: path=db/old-fts.md" in old_read

    # Fuzzy stem resolution + outline + section reads on read_kb
    outline_text = _extract_text(
        await server.call_tool("read_kb", {"path": "wal-locks", "outline": True})
    )
    assert "## Setup" in outline_text
    assert "## Pitfalls" in outline_text

    sec_text = _extract_text(
        await server.call_tool("read_kb", {"path": "wal-locks", "section": "Pitfalls"})
    )
    assert "Avoid long writes." in sec_text
    assert "busy_timeout=5000" not in sec_text


def test_git_vault_history_restore_and_linter_new_checks(tmp_path: Path):
    home = tmp_path / ".kovara"
    home.mkdir()
    (home / "config.toml").write_text("[git]\nauto_commit = true\n", encoding="utf-8")
    cfg = KovaraConfig.load(home=home)
    vault = Vault(cfg)
    index = SearchIndex(vault, cfg)
    votes = VoteStore(vault, index)

    vault.git.init_repo()
    subprocess.run(
        ["git", "config", "user.name", "Tester"], cwd=str(vault.root), check=True
    )
    subprocess.run(
        ["git", "config", "user.email", "tester@example.com"], cwd=str(vault.root), check=True
    )

    vault.create("ops/deploy", title="Deploy Guide", summary="Version one", body="v1 content")
    vault.update("ops/deploy", body="v2 content")
    hist = vault.git.history("ops/deploy.md")
    assert len(hist) >= 2

    # Restore v1 and verify content reverts
    vault.git.restore(hist[-1]["sha"], "ops/deploy.md")
    assert "v1 content" in vault.read("ops/deploy.md").body

    # Single downvote triggers DISPUTED lint check; similar docs trigger SIMILAR_DOCS
    votes.vote("ops/deploy.md", "down", reason="Needs updated flags", by="claude-code")
    vault.create(
        "ops/deploy-notes",
        title="Deploy Guide Checklist",
        summary="Version one deploy guide",
        body="Overlapping deploy guide.",
    )
    issues = VaultLinter(vault, votes).run()
    codes = {i.code for i in issues}
    assert "DISPUTED" in codes
    assert "SIMILAR_DOCS" in codes

    # Unparsed timestamp preservation sanity
    parsed = parse_markdown("t.md", "---\ntitle: T\ncreated_at: 2026-01-01\n---\nBody\n")
    assert parsed.created_at == "2026-01-01T00:00:00Z"
    assert os.environ.get("KOVARA_HOME") != str(home)
