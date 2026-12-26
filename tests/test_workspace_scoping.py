"""Tests for git-aware workspace identity and scope matching across moved directories."""

from __future__ import annotations

import shutil
from pathlib import Path

from kovara.models import KnowledgeDoc
from kovara.workspace import (
    build_origin_from_workspace,
    canonicalize_git_remote,
    detect_workspace,
    doc_matches_workspace,
)
from tests.conftest import init_git_repo


def test_canonicalize_git_remote_variants():
    assert canonicalize_git_remote("git@github.com:crissNb/kovara.git") == "github.com/crissnb/kovara"
    assert (
        canonicalize_git_remote("https://github.com/crissNb/kovara.git")
        == "github.com/crissnb/kovara"
    )
    assert (
        canonicalize_git_remote("ssh://git@gitlab.com/team/sub/service.git")
        == "gitlab.com/team/sub/service"
    )
    assert canonicalize_git_remote("github.com/crissNb/kovara") == "github.com/crissnb/kovara"


def test_project_scope_survives_directory_move_via_remote_and_root_commit(tmp_path: Path):
    # Case 1: repo with git remote moves to a completely new path on disk
    repo_a = init_git_repo(tmp_path / "old-location" / "kovara", "git@github.com:crissNb/kovara.git")
    ws_old = detect_workspace(repo_a)
    assert ws_old.repo == "github.com/crissnb/kovara"
    assert ws_old.root_commit is not None

    origin_a = build_origin_from_workspace(ws_old)
    doc_a = KnowledgeDoc(
        path="kovara/mcp.md",
        title="MCP Notes",
        scope="project",
        origin=origin_a,
    )

    moved_a = tmp_path / "new-location" / "renamed-kovara"
    shutil.move(str(repo_a), str(moved_a))
    ws_moved = detect_workspace(moved_a)
    eligible, reason = doc_matches_workspace(doc_a, ws_moved)
    assert eligible is True
    assert reason == "project_repo"

    # Case 2: local-only git repo with NO remote still matches after move via root_commit!
    local_repo = init_git_repo(tmp_path / "local-a" / "secret-app", remote_url=None)
    ws_local_old = detect_workspace(local_repo)
    assert ws_local_old.repo is None
    assert ws_local_old.root_commit is not None

    doc_local = KnowledgeDoc(
        path="secret-app/arch.md",
        title="Secret Arch",
        scope="project",
        origin=build_origin_from_workspace(ws_local_old),
    )

    moved_local = tmp_path / "local-b" / "different-name"
    shutil.move(str(local_repo), str(moved_local))
    ws_local_moved = detect_workspace(moved_local)
    eligible_local, reason_local = doc_matches_workspace(doc_local, ws_local_moved)
    assert eligible_local is True
    assert reason_local == "project_root_commit"

    # Case 3: completely unrelated repo does NOT match project-scoped doc
    other_repo = init_git_repo(tmp_path / "other" / "web-app", "https://github.com/acme/web-app.git")
    ws_other = detect_workspace(other_repo)
    eligible_other, reason_other = doc_matches_workspace(doc_a, ws_other)
    assert eligible_other is False
    assert reason_other == "other_project"

    # Case 4: global preference originated in kovara STILL surfaces in other_repo
    pref_doc = KnowledgeDoc(
        path="preferences/style.md",
        title="Style Prefs",
        scope="global",
        origin=origin_a,
    )
    eligible_pref, reason_pref = doc_matches_workspace(pref_doc, ws_other)
    assert eligible_pref is True
    assert reason_pref == "global"
