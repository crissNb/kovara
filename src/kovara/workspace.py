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
from concurrent.futures import ThreadPoolExecutor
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


def _modified(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _git_config_file(dot_git: Path) -> Path:
    """The repository's config; in worktrees and submodules ``.git`` is a file that leads to it."""
    if dot_git.is_dir():
        return dot_git / "config"
    try:
        git_dir = dot_git.parent / dot_git.read_text("utf-8").removeprefix("gitdir:").strip()
        shared = git_dir / "commondir"
        return (git_dir / shared.read_text("utf-8").strip() if shared.exists() else git_dir) / "config"
    except (OSError, UnicodeDecodeError):
        return dot_git


def _fingerprint(folder: Path) -> tuple[object, ...]:
    """Changes whenever detecting the workspace again could give another result."""
    for root in (folder, *folder.parents):
        dot_git = root / ".git"
        if dot_git.exists():
            return str(dot_git), _modified(_git_config_file(dot_git)), _modified(root)
    return (_modified(folder),)


_detected: dict[Path, tuple[tuple[object, ...], WorkspaceIdentity]] = {}


def detect_workspace(cwd: str | Path | None = None) -> WorkspaceIdentity:
    """Detect canonical repo identity and lightweight stack hints for a directory."""
    folder = Path(cwd or os.environ.get("KOVARA_CWD") or os.getcwd()).expanduser()
    try:
        folder = folder.resolve()
    except OSError:
        folder = Path(os.path.abspath(str(folder)))

    fingerprint = _fingerprint(folder)
    known = _detected.get(folder)
    if known is not None and known[0] == fingerprint:
        return known[1]
    found = _detect(folder)
    # The first commit of a repository, or the rest of a shallow clone, may still arrive
    if found.git_root is None or found.root_commit is not None:
        if len(_detected) >= 256:
            _detected.clear()
        _detected[folder] = (fingerprint, found)
    return found


def _remote_url(git_root: Path) -> str | None:
    if url := _run_git(["remote", "get-url", "origin"], git_root):
        return url
    remotes = _run_git(["remote"], git_root)
    return _run_git(["remote", "get-url", remotes.splitlines()[0]], git_root) if remotes else None


def _root_commit(git_root: Path) -> str | None:
    # --reverse picks the oldest initial root commit stably even after subtree merges
    commits = _run_git(["rev-list", "--max-parents=0", "--reverse", "HEAD"], git_root)
    return commits.splitlines()[0][:12] if commits else None


def _detect(folder: Path) -> WorkspaceIdentity:
    probe_dir = folder if folder.is_dir() else folder.parent
    top = None
    if probe_dir.exists():
        top = _run_git(["rev-parse", "--show-toplevel", "--is-shallow-repository"], probe_dir)
    git_root: Path | None = None
    repo_slug: str | None = None
    root_commit: str | None = None
    if top:
        root, _, shallow = top.rpartition("\n")
        git_root = Path(root).resolve()
        with ThreadPoolExecutor(2) as pool:
            remote = pool.submit(_remote_url, git_root)
            # In a shallow clone the oldest commit present is not the first one
            if shallow != "true":
                root_commit = _root_commit(git_root)
            repo_slug = canonicalize_git_remote(remote.result())

    anchor = git_root or probe_dir
    return WorkspaceIdentity(
        cwd=str(folder),
        git_root=str(git_root) if git_root else None,
        repo=repo_slug,
        root_commit=root_commit,
        project_name=anchor.name.lower() if anchor.name else None,
        stack_hints=_detect_stack_hints(anchor) if anchor.is_dir() else [],
    )


def workspace_for_server(
    cwd: str | None, *, guess: bool = True
) -> tuple[WorkspaceIdentity | None, bool]:
    """Find the workspace an MCP client works in, and whether it is only a guess.

    Uses the tool argument, then the environment (Claude Code sets CLAUDE_PROJECT_DIR; other
    clients can be configured to set KOVARA_CWD), then the server's own folder if that is in a git
    repository. MCP roots would be another source but are deprecated since protocol 2026-07-28.
    ``guess`` has to be off for a server that several clients share: only the argument counts then.
    """
    surroundings = (os.environ.get("KOVARA_CWD"), os.environ.get("CLAUDE_PROJECT_DIR"))
    for value in (cwd, *(surroundings if guess else ())):
        # Relative paths and unexpanded variables ("${workspaceFolder}") say nothing
        folder = Path((value or "").strip()).expanduser()
        if folder.is_absolute() and folder.exists():
            return detect_workspace(folder), False
    if not guess:
        return None, False
    own = detect_workspace(os.getcwd())
    return (own, True) if own.git_root else (None, False)


def head_commit(ws: WorkspaceIdentity) -> str | None:
    if ws.git_root is None:
        return None
    return _run_git(["rev-parse", "--short=12", "--verify", "HEAD"], Path(ws.git_root))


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
        head_commit=head_commit(ws),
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


def is_inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def _path_matches(origin_path: str | None, ws: WorkspaceIdentity) -> bool:
    """Match exact directory or subdirectory inside origin_path (never ancestors like $HOME)."""
    if not origin_path:
        return False
    try:
        orig = Path(origin_path).expanduser().resolve()
        active = Path(ws.git_root or ws.cwd).expanduser().resolve()
    except OSError:
        return False
    return is_inside(active, orig)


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
        another_repository = (
            doc.origin.root_commit and ws.root_commit and doc.origin.root_commit != ws.root_commit
        )
        if (
            not doc.origin.repo
            and not ws.repo
            and not another_repository
            and _path_matches(doc.origin.path, ws)
        ):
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
