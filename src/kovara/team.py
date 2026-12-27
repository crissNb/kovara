"""Notes that a repository brings along in its ``.kovara/`` folder, for everyone who works on it.

Whoever can commit there could give instructions to agents this way. So these notes are only used
after the user agreed to that for the repository, and always say that the user did not write them.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kovara.config import GitConfig, KovaraConfig
from kovara.lifecycle import inactive_reason
from kovara.locking import vault_file_lock
from kovara.markdown import atomic_write_text
from kovara.models import KnowledgeDoc, SearchHit, WorkspaceIdentity
from kovara.services import Services
from kovara.workspace import detect_workspace, is_inside

FOLDER = ".kovara"
_MIN_SHARE_OF_BEST = 0.35  # as within one vault, see kovara.search

_services: dict[Path, Services] = {}  # one per repository, since embedding models load slowly


@dataclass(slots=True)
class Found:
    """What a search in the vault and the notes of the repository returned."""

    hits: list[SearchHit]
    folders: dict[str, str] = field(default_factory=dict)  # folders of the hits and what they hold


class TeamNotes:
    def __init__(self, config: KovaraConfig) -> None:
        self.config = config
        self._agreed_path = config.home / "trusted_repos.json"

    # --- which repositories the user agreed to ---

    @staticmethod
    def _key(workspace: WorkspaceIdentity) -> str:
        """The remote, so that other clones and worktrees count too, or else the folder."""
        return workspace.repo or str(workspace.git_root)

    def _agreed(self) -> list[str]:
        try:
            keys = json.loads(self._agreed_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [key for key in keys if isinstance(key, str)] if isinstance(keys, list) else []

    def is_trusted(self, workspace: WorkspaceIdentity) -> bool:
        return workspace.git_root is not None and self._key(workspace) in self._agreed()

    def _agree(self, workspace: WorkspaceIdentity, *, agreed: bool) -> None:
        key = self._key(workspace)
        with vault_file_lock(self.config.lock_path):
            keys = [k for k in self._agreed() if k != key] + ([key] if agreed else [])
            atomic_write_text(self._agreed_path, json.dumps(keys, indent=2) + "\n")

    def trust(self, workspace: WorkspaceIdentity) -> None:
        self._agree(workspace, agreed=True)

    def untrust(self, workspace: WorkspaceIdentity) -> None:
        self._agree(workspace, agreed=False)

    # --- their notes ---

    def _folder_path(self, workspace: WorkspaceIdentity) -> Path | None:
        if workspace.git_root is None or self.config.team_root is not None:
            return None
        folder = Path(workspace.git_root) / FOLDER
        own = (self.config.home.resolve(), self.config.vault_dir.resolve())
        # A link could lead anywhere, and in a repository of dotfiles this is Kovara's own folder
        if folder.is_symlink() or any(is_inside(path, folder.resolve()) for path in own):
            return None
        return folder

    def folder(self, workspace: WorkspaceIdentity | None) -> Path | None:
        """The ``.kovara/`` folder of the repository, if there is one."""
        folder = self._folder_path(workspace) if workspace else None
        return folder if folder and folder.is_dir() else None

    def config_for(self, workspace: WorkspaceIdentity) -> KovaraConfig:
        """Settings to work on the notes of the repository; index and votes stay in Kovara's home."""
        folder = self._folder_path(workspace)
        if folder is None:
            raise ValueError(f"No git repository that can hold team notes: {workspace.cwd}")
        root = folder.parent
        digest = hashlib.sha256(str(root).encode()).hexdigest()[:12]
        home = self.config.home / "team" / f"{root.name}-{digest}"
        return dataclasses.replace(
            self.config,
            home=home,
            vault_dir=folder,
            db_path=home / "index.sqlite",
            votes_log_path=home / "votes.jsonl",
            lock_path=home / "vault.lock",
            git=GitConfig(auto_commit=False),
            team_root=root,
        )

    def _build(self, workspace: WorkspaceIdentity) -> Services:
        config = self.config_for(workspace)
        known = _services.get(config.vault_dir)
        if known is None or known.config != config:
            known = _services[config.vault_dir] = Services.build(config)
        return known

    def services(self, workspace: WorkspaceIdentity | None) -> Services | None:
        """Access to the notes of the repository, if it has any and the user agreed."""
        if workspace is None or not self.folder(workspace) or not self.is_trusted(workspace):
            return None
        return self._build(workspace)

    def notice(self, workspace: WorkspaceIdentity | None) -> str:
        """What to say about notes that the user has not agreed to yet."""
        folder = self.folder(workspace)
        if workspace is None or folder is None or self.is_trusted(workspace):
            return ""
        if next(folder.rglob("*.md"), None) is None:
            return ""
        return (
            f"This repository has team notes in {FOLDER}/, which Kovara leaves out until the user "
            "agrees. Tell them to run `kovara-cli team trust` in their terminal."
        )

    def notes(self, workspace: WorkspaceIdentity | None) -> list[KnowledgeDoc]:
        """Current notes of the repository with full paths, pinned ones first, then the newest."""
        services = self.services(workspace)
        if services is None:
            return []
        notes = [n for n in services.index.list_notes() if inactive_reason(n) is None]
        notes.sort(key=lambda n: n.updated_at or "", reverse=True)
        notes.sort(key=lambda n: not n.pinned)
        return [n.model_copy(update={"path": _full(services, n.path)}) for n in notes]

    def locate(self, ref: str, workspace: WorkspaceIdentity | None) -> tuple[Services, str] | None:
        """The note meant by a path into a ``.kovara/`` folder, or None for all other paths."""
        path = Path(ref.strip()).expanduser()
        if path.parts[:1] == (FOLDER,) and workspace and workspace.git_root:
            path = Path(workspace.git_root) / path
        if not path.is_absolute() or FOLDER not in path.parts or ".." in path.parts:
            return None
        depth = path.parts.index(FOLDER)
        root = Path(*path.parts[:depth])
        if not root.is_dir():
            return None
        repository = detect_workspace(root)
        if repository.git_root != str(root.resolve()) or not self.folder(repository):
            return None
        services = self.services(repository)
        if services is None:
            raise ValueError(self.notice(repository) or f"No notes in {root / FOLDER}")
        return services, "/".join(path.parts[depth + 1 :])

    def search(
        self,
        personal: Services,
        query: str,
        *,
        workspace: WorkspaceIdentity | None,
        limit: int,
        include_all_projects: bool = False,
        **filters: Any,
    ) -> Found:
        """Search the vault and the notes of the repository, and count what was found."""
        everything = include_all_projects or self.config.team_root is not None
        hits = personal.index.search(
            query, workspace=workspace, limit=limit, include_all_projects=everything, **filters
        )
        found = Found(hits)
        team = self.services(workspace)
        if team is not None:
            theirs = team.index.search(
                query, workspace=workspace, limit=limit, include_all_projects=True, **filters
            )
            ranked = sorted([*hits, *theirs], key=lambda hit: -hit.score)
            kept = [h for h in ranked if h.score >= _MIN_SHARE_OF_BEST * ranked[0].score][:limit]
            theirs = [hit for hit in theirs if any(hit is k for k in kept)]
            hits = [hit for hit in hits if any(hit is k for k in kept)]
            found = Found(kept)
            _count(team, theirs)
            about = team.index.folder_summaries([hit.path for hit in theirs])
            found.folders = {_full(team, folder): text for folder, text in about.items()}
            for hit in theirs:
                _show_full_paths(team, hit)
        _count(personal, hits)
        found.folders = personal.index.folder_summaries([h.path for h in hits]) | found.folders
        return found


def _full(services: Services, path: str) -> str:
    return str(services.vault.root / path)


def _count(services: Services, hits: Iterable[SearchHit]) -> None:
    services.usage.record("found", [hit.path for hit in hits])


def _show_full_paths(services: Services, hit: SearchHit) -> None:
    hit.team = True
    hit.path = _full(services, hit.path)
    hit.superseded_by = hit.superseded_by and _full(services, hit.superseded_by)
    hit.linked_from = hit.linked_from and _full(services, hit.linked_from)
    hit.contradicted_by = [_full(services, path) for path in hit.contradicted_by]
