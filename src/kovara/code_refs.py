"""Files of a repository that a note describes, and whether they changed since it was checked.

A note stores a hash of each file. Dates or commits would not do: the usual order is to change
code, write the note, then commit, and squashing or rebasing gives the same code a new commit.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from kovara.models import CodeRef, KnowledgeDoc, WorkspaceIdentity
from kovara.workspace import detect_workspace, head_commit, is_inside

_LINE_SUFFIX_RE = re.compile(r"(?::\d+(?:[:-]\d+)*|#L?\d+(?:-L?\d+)?)$")


@dataclass(slots=True, frozen=True)
class StaleCodeRef:
    path: str
    problem: Literal["changed", "missing"]
    checked_commit: str | None = None

    def describe(self) -> str:
        if self.problem == "missing":
            return f"{self.path} no longer exists"
        since = f" (`git diff {self.checked_commit} -- {self.path}`)" if self.checked_commit else ""
        return f"{self.path} changed since this note was last checked{since}"


def _root_of(workspace: WorkspaceIdentity) -> Path:
    return Path(workspace.git_root or workspace.cwd)


def is_project_of(doc: KnowledgeDoc, workspace: WorkspaceIdentity) -> bool:
    origin = doc.origin
    if origin is None:
        return False
    if origin.repo and workspace.repo:
        return origin.repo == workspace.repo
    if origin.root_commit and workspace.root_commit:
        return origin.root_commit == workspace.root_commit
    return bool(origin.path) and Path(origin.path) == _root_of(workspace)


def _checkout_of(doc: KnowledgeDoc, workspace: WorkspaceIdentity | None) -> Path | None:
    """The note's project on this computer: the active folder, or where the note was written."""
    if workspace is not None and is_project_of(doc, workspace):
        return _root_of(workspace)
    if doc.origin and doc.origin.path and Path(doc.origin.path).is_dir():
        written_in = detect_workspace(doc.origin.path)
        if is_project_of(doc, written_in):
            return _root_of(written_in)
    return None


def _file_hash(file: Path) -> str | None:
    """Identify the content of a file; None for a folder, of which only the existence counts."""
    if not file.is_file():
        return None
    return hashlib.sha256(file.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:12]


def new_code_refs(refs: list[str], workspace: WorkspaceIdentity) -> list[CodeRef]:
    """References as they are stored: relative to the repository, with the current content."""
    root = _root_of(workspace).resolve()
    found: dict[str, CodeRef] = {}
    for ref in filter(None, (r.strip() for r in refs)):
        for name in dict.fromkeys((ref, _LINE_SUFFIX_RE.sub("", ref))):
            for base in (root, Path(workspace.cwd)):
                file = (base / name).resolve()
                if file.exists() and is_inside(file, root) and ".git" not in file.parts:
                    path = file.relative_to(root).as_posix()
                    found.setdefault(path, CodeRef(path=path, hash=_file_hash(file)))
                    break
            else:
                continue
            break
        else:
            raise ValueError(f"No such file in {root}: {ref}")
    return list(found.values())


def stale_code_refs(doc: KnowledgeDoc, workspace: WorkspaceIdentity | None) -> list[StaleCodeRef]:
    """References that no longer fit the note; empty if its repository is not on this computer."""
    root = _checkout_of(doc, workspace) if doc.code_refs else None
    if root is None:
        return []
    commit = doc.origin.head_commit if doc.origin else None
    stale: list[StaleCodeRef] = []
    for ref in doc.code_refs:
        file = (root / ref.path).resolve()
        if not file.exists() or not is_inside(file, root.resolve()):
            stale.append(StaleCodeRef(ref.path, "missing"))
        elif ref.hash and file.is_file() and _file_hash(file) != ref.hash:
            stale.append(StaleCodeRef(ref.path, "changed", commit))
    return stale


def renew_code_refs(doc: KnowledgeDoc, workspace: WorkspaceIdentity | None) -> None:
    """Record that the note fits the code as it is now, if ``workspace`` is its project."""
    if workspace is None or doc.origin is None or not is_project_of(doc, workspace):
        return
    root = _root_of(workspace)
    doc.origin.head_commit = head_commit(workspace) or doc.origin.head_commit
    for ref in doc.code_refs:
        file = (root / ref.path).resolve()
        if is_inside(file, root.resolve()):
            ref.hash = _file_hash(file) or ref.hash
