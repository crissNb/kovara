"""Git-aware workspace identity detection and knowledge scope matching.

Directory paths on disk can change (moved clones, worktrees, different machines).
We resolve a working directory to a layered identity ordered by stability:
  1. Canonical git remote slug (e.g. ``github.com/crissnb/kovara``)
  2. Initial git root commit hash (stable for local-only repos without a remote)
  3. Resolved filesystem path (fallback for non-git directories)
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from kovara.git_vault import clean_git_env
from kovara.models import KnowledgeDoc, Origin, WorkspaceIdentity

_SCP_REMOTE_RE = re.compile(r"^(?:[^@]+@)?([^:/]+):(.+)$")

_STACK_MARKERS: dict[str, tuple[str, ...]] = {
    "pyproject.toml": ("python",),
    "requirements.txt": ("python",),
    "setup.py": ("python",),
    "uv.lock": ("python", "uv"),
    "package.json": ("javascript", "node"),
    "tsconfig.json": ("typescript",),
    "bun.lock": ("bun", "typescript"),
    "bun.lockb": ("bun", "typescript"),
    "Cargo.toml": ("rust",),
    "go.mod": ("go",),
    "Dockerfile": ("docker",),
    "docker-compose.yml": ("docker",),
    "compose.yaml": ("docker",),
    "Makefile": ("make",),
    "Package.swift": ("swift",),
    "Gemfile": ("ruby",),
    "pom.xml": ("java",),
    "build.gradle": ("java", "gradle"),
    "build.gradle.kts": ("kotlin", "gradle"),
    "terraform.tf": ("terraform",),
    "main.tf": ("terraform",),
    "next.config.ts": ("nextjs", "react"),
    "next.config.mjs": ("nextjs", "react"),
    "vite.config.ts": ("vite",),
}


def canonicalize_git_remote(url: str | None) -> str | None:
    """Normalize SSH/HTTPS git remote URLs into lowercase ``host/owner/repo``."""
    if not url:
        return None
    raw = url.strip()
    if not raw:
        return None

    host = ""
    path = ""

    if "://" in raw:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        path = parsed.path
    else:
        match = _SCP_REMOTE_RE.match(raw)
        if match:
            host = match.group(1).lower()
            path = match.group(2)
        else:
            cleaned = raw.strip("/").removesuffix(".git")
            return cleaned.lower() or None

    cleaned_path = path.strip("/").removesuffix(".git")
    if not host and not cleaned_path:
        return None
    if host and cleaned_path:
        return f"{host}/{cleaned_path}".lower()
    return (host or cleaned_path).lower()


def _run_git(args: list[str], cwd: Path) -> str | None:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
            env=clean_git_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    output = proc.stdout.strip()
    return output or None


def _detect_stack_hints(root: Path) -> list[str]:
    hints: set[str] = set()
    try:
        entries = {entry.name for entry in root.iterdir()}
    except OSError:
        return []
    for filename, tags in _STACK_MARKERS.items():
        if filename in entries:
            hints.update(tags)
    return sorted(hints)


def detect_workspace(cwd: str | Path | None = None) -> WorkspaceIdentity:
    """Detect canonical repo identity and lightweight stack hints for a directory."""
    raw_cwd = cwd or os.environ.get("KOVARA_CWD") or os.getcwd()
    resolved = Path(raw_cwd).expanduser()
    try:
        resolved = resolved.resolve()
    except OSError:
        resolved = Path(os.path.abspath(str(resolved)))

    probe_dir = resolved if resolved.is_dir() else resolved.parent
    git_root_str = _run_git(["rev-parse", "--show-toplevel"], probe_dir) if probe_dir.exists() else None
    git_root = Path(git_root_str).resolve() if git_root_str else None

    repo_slug: str | None = None
    root_commit: str | None = None
    if git_root is not None:
        remote_url = _run_git(["remote", "get-url", "origin"], git_root)
        if not remote_url:
            remotes = _run_git(["remote"], git_root)
            if remotes:
                first_remote = remotes.splitlines()[0].strip()
                if first_remote:
                    remote_url = _run_git(["remote", "get-url", first_remote], git_root)
        repo_slug = canonicalize_git_remote(remote_url)

        # --reverse picks the oldest initial root commit stably even after subtree merges
        root_commits = _run_git(["rev-list", "--max-parents=0", "--reverse", "HEAD"], git_root)
        if root_commits:
            first_line = root_commits.splitlines()[0].strip()
            if first_line:
                root_commit = first_line[:12]

    anchor = git_root or probe_dir
    project_name = anchor.name.lower() if anchor.name else None
    stack_hints = _detect_stack_hints(anchor) if anchor.is_dir() else []

    return WorkspaceIdentity(
        cwd=str(resolved),
        git_root=str(git_root) if git_root else None,
        repo=repo_slug,
        root_commit=root_commit,
        project_name=project_name,
        stack_hints=stack_hints,
    )


def workspace_for_server(cwd: str | None) -> tuple[WorkspaceIdentity | None, bool]:
    """Find the workspace an MCP client works in, and whether it is only a guess.

    Uses the tool argument, then the environment (Claude Code sets CLAUDE_PROJECT_DIR; other
    clients can be configured to set KOVARA_CWD), then the server's own folder if that is in a git
    repository. MCP roots would be another source but are deprecated since protocol 2026-07-28.
    """
    for value in (cwd, os.environ.get("KOVARA_CWD"), os.environ.get("CLAUDE_PROJECT_DIR")):
        # Relative paths and unexpanded variables ("${workspaceFolder}") say nothing
        folder = Path((value or "").strip()).expanduser()
        if folder.is_absolute() and folder.exists():
            return detect_workspace(folder), False
    own = detect_workspace(os.getcwd())
    return (own, True) if own.git_root else (None, False)


def build_origin_from_workspace(
    ws: WorkspaceIdentity,
    captured_at: str | None = None,
) -> Origin:
    """Create provenance Origin metadata from a detected workspace."""
    return Origin(
        repo=ws.repo,
        root_commit=ws.root_commit,
        path=ws.git_root or ws.cwd,
        captured_at=captured_at,
    )


def _repo_target_matches(target: str, ws: WorkspaceIdentity) -> bool:
    norm = canonicalize_git_remote(target)
    if not norm:
        return False
    if ws.repo:
        if norm == ws.repo:
            return True
        if "/" in norm and ws.repo.endswith(f"/{norm}"):
            return True
        if "/" not in norm and ws.repo.rsplit("/", 1)[-1] == norm:
            return True
    return bool("/" not in norm and ws.project_name and norm == ws.project_name)


def _path_matches(origin_path: str | None, ws: WorkspaceIdentity) -> bool:
    """Match exact directory or subdirectory inside origin_path (never ancestors like $HOME)."""
    if not origin_path:
        return False
    try:
        orig = Path(origin_path).expanduser().resolve()
        active = Path(ws.git_root or ws.cwd).expanduser().resolve()
    except OSError:
        return False
    return active == orig or orig in active.parents


def doc_matches_workspace(
    doc: KnowledgeDoc,
    ws: WorkspaceIdentity | None,
) -> tuple[bool, str]:
    """Determine whether a document is in scope for the active workspace.

    Returns ``(eligible, match_reason)``.
    """
    if doc.scope == "global":
        if ws and doc.origin and doc.origin.repo and ws.repo == doc.origin.repo:
            return True, "global_same_origin"
        return True, "global"

    if ws is None:
        return False, "no_workspace"

    # 1. Explicit applies_to list is authoritative when present
    if doc.applies_to:
        for target in doc.applies_to:
            if _repo_target_matches(target, ws):
                return True, "project_applies_to"
            if target.startswith(("/", "~")) and _path_matches(target, ws):
                return True, "project_applies_path"
        return False, "other_project"

    # 2. Match via origin provenance (repo slug -> root commit fallback -> path fallback)
    if doc.origin:
        if doc.origin.repo and _repo_target_matches(doc.origin.repo, ws):
            return True, "project_repo"
        if (
            not (doc.origin.repo and ws.repo)
            and doc.origin.root_commit
            and ws.root_commit
            and doc.origin.root_commit == ws.root_commit
        ):
            return True, "project_root_commit"
        if not doc.origin.repo and not doc.origin.root_commit and _path_matches(doc.origin.path, ws):
            return True, "project_path"
        if not doc.origin.repo and not ws.repo and _path_matches(doc.origin.path, ws):
            return True, "project_path"

    return False, "other_project"


def workspace_stack_overlap(doc: KnowledgeDoc, ws: WorkspaceIdentity | None) -> int:
    """Count overlapping stack hints between a document's tags/path and active workspace."""
    if not ws or not ws.stack_hints:
        return 0
    hints = set(ws.stack_hints)
    doc_tokens = {t.lower() for t in doc.tags}
    path_parts = {p.lower() for p in re.split(r"[/._-]+", doc.path) if p}
    return len(hints & (doc_tokens | path_parts))
