"""Saving and changing notes, shared by the command line and the MCP server."""

from __future__ import annotations

from typing import Any

from kovara.code_refs import is_project_of, new_code_refs
from kovara.index import SearchIndex
from kovara.markdown import normalize_doc_path, utc_now_iso
from kovara.models import KnowledgeDoc, Origin, Scope, SearchHit, WorkspaceIdentity
from kovara.vault import Vault
from kovara.workspace import build_origin_from_workspace


def title_of(path: str, body: str, title: str | None = None) -> str:
    """The given title, else the first heading of the text, else the file name."""
    if title and title.strip():
        return title.strip()
    heading = next((line[2:].strip() for line in body.splitlines() if line.startswith("# ")), "")
    stem = normalize_doc_path(path).rsplit("/", 1)[-1].removesuffix(".md")
    return heading or stem.replace("-", " ").replace("_", " ").title()


def add_note(
    vault: Vault,
    index: SearchIndex,
    path: str,
    *,
    body: str,
    workspace: WorkspaceIdentity | None,
    title: str | None = None,
    summary: str = "",
    scope: Scope = "global",
    tags: list[str] | None = None,
    applies_to: list[str] | None = None,
    code_refs: list[str] | None = None,
    overwrite: bool = False,
    look_for_similar: bool = True,
    with_origin: bool = True,
    **fields: Any,
) -> tuple[KnowledgeDoc, list[SearchHit]]:
    """Save a new note and return it together with existing notes that say much the same.

    Unless ``with_origin`` is off, the note records the ``workspace`` it was learned in.
    """
    title = title_of(path, body, title)
    if code_refs and workspace is None:
        raise ValueError("Files can only be named together with the repository they are in.")
    if scope == "project" and workspace is None and not applies_to:
        raise ValueError("A project note needs the repository it belongs to.")
    origin = None
    if workspace and with_origin:
        origin = build_origin_from_workspace(workspace, captured_at=utc_now_iso())
    applies_to = list(applies_to or [])
    if scope == "project" and not applies_to and origin and origin.repo:
        applies_to = [origin.repo]

    similar = []
    if look_for_similar:
        similar = index.find_similar(
            title=title,
            summary=summary,
            tags=tags,
            exclude_path=normalize_doc_path(path) if overwrite else None,
            cwd=workspace.cwd if workspace else None,
        )
    doc = vault.create(
        path,
        title=title,
        body=body,
        summary=summary,
        scope=scope,
        tags=tags or [],
        origin=origin,
        applies_to=applies_to,
        code_refs=new_code_refs(code_refs, workspace) if code_refs and workspace else [],
        overwrite=overwrite,
        **fields,
    )
    index.sync(force=False)
    return doc, similar


def change_note(
    vault: Vault,
    index: SearchIndex,
    path: str,
    *,
    workspace: WorkspaceIdentity | None,
    scope: Scope | None = None,
    applies_to: list[str] | None = None,
    code_refs: list[str] | None = None,
    refresh_origin: bool = False,
    **changes: Any,
) -> KnowledgeDoc:
    """Change an existing note; ``path`` must be exact.

    The note is bound to ``workspace`` if ``refresh_origin`` asks for it, or if it becomes a
    project note and does not belong to any project yet.
    """
    existing = vault.read(path)
    old = existing.origin or Origin()
    unbound = not (existing.applies_to or old.repo or old.root_commit or old.path)
    origin = None
    if refresh_origin or (scope == "project" and unbound and applies_to is None):
        if workspace is None:
            raise ValueError("A project note needs the repository it belongs to.")
        origin = build_origin_from_workspace(workspace, captured_at=utc_now_iso())
        if applies_to is None and origin.repo:
            if unbound and "project" in (scope, existing.scope):
                applies_to = [origin.repo]
            elif old.repo in existing.applies_to:
                applies_to = [
                    origin.repo if repo == old.repo else repo for repo in existing.applies_to
                ]

    refs = None if code_refs is None else []
    if code_refs:
        if workspace is None:
            raise ValueError("Files can only be named together with the repository they are in.")
        refs = new_code_refs(code_refs, workspace)
        if refs and origin is None and not is_project_of(existing, workspace):
            raise ValueError(
                f"{path} does not belong to {workspace.git_root or workspace.cwd}, so its files "
                "cannot be checked there. Pass its repository as --cwd, or add --refresh-origin."
            )
    doc = vault.update(
        path,
        scope=scope,
        applies_to=applies_to,
        code_refs=refs,
        origin=origin,
        workspace=workspace,
        **changes,
    )
    index.sync(force=False)
    return doc
