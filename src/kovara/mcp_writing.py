"""The two optional MCP tools that change the vault. Deleting and moving stay with kovara-cli."""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from kovara.agents import agent_from_client
from kovara.authoring import add_note, change_note
from kovara.models import KnowledgeDoc, NoteKind, Scope, WorkspaceIdentity
from kovara.services import ServiceCache, Services
from kovara.vault import DocExistsError, DocNotFoundError
from kovara.workspace import workspace_for_server


def _client(ctx: Context) -> str:
    params = ctx.session.client_params
    return agent_from_client(params.client_info.name if params else "")


def _explained(exc: Exception) -> ToolError:
    if isinstance(exc, DocNotFoundError):
        hint = f"Did you mean: {', '.join(exc.candidates)}" if exc.candidates else "Use search_kb."
        return ToolError(f"{exc}. {hint}")
    if isinstance(exc, DocExistsError):
        return ToolError(f"{exc}. Read it, then use mode='append' or mode='replace'.")
    return ToolError(str(exc))


def _change(
    services: Services, path: str, *, mode: str, content: str, find: str | None, section: str | None, **fields: Any
) -> KnowledgeDoc:
    edit: dict[str, Any] = {}
    if mode == "append" and content:
        edit = {"append": content, "section": section}
    elif mode == "replace" and find:
        edit = {"find": find, "replace": content, "section": section}
    elif mode == "replace" and content:
        if not section:
            raise ValueError(
                "Say what to replace: pass find (exact text that occurs once) or section (a heading)."
            )
        edit = {"body": content, "section": section}
    elif not any(fields[name] for name in ("title", "summary", "kind", "scope", "add_tags", "code_refs")):
        raise ValueError("Nothing to change: pass content, or a field such as summary.")
    return change_note(services.vault, services.index, path, **edit, **fields)


def add_write_tools(server: MCPServer, cache: ServiceCache, *, guess_workspace: bool) -> None:
    @server.tool(
        name="upsert_kb",
        title="Kovara: Save Knowledge Note",
        description=(
            "Save a lesson, decision or preference as a Kovara note, or change a note. Search "
            "first and extend the note that covers the topic instead of adding a second one. Save "
            "only what the next session could not find out quickly itself, never credentials. "
            "mode=create needs summary and content, and never overwrites. Metadata that you "
            "leave out stays as it is."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
        ),
        structured_output=False,
    )
    def upsert_kb(
        ctx: Context,
        path: Annotated[
            str, Field(description="Note path, e.g. 'databases/sqlite-wal.md'; folders are created.")
        ],
        content: Annotated[
            str, Field(description="Markdown to save, append, or put in place of the old text.")
        ] = "",
        mode: Annotated[
            Literal["create", "append", "replace"],
            Field(description="replace needs find or section to say what to replace."),
        ] = "create",
        find: Annotated[
            str | None, Field(description="With replace: exact text that occurs once.")
        ] = None,
        section: Annotated[
            str | None, Field(description="Only change the text under this heading.")
        ] = None,
        title: str | None = None,
        summary: Annotated[
            str | None,
            Field(description="One sentence with the key fact; search results show it."),
        ] = None,
        kind: NoteKind | None = None,
        scope: Annotated[
            Scope | None,
            Field(description="'project' if it only concerns one repository; default 'global'."),
        ] = None,
        tags: Annotated[list[str] | None, Field(description="Tags to add.")] = None,
        code_refs: Annotated[
            list[str] | None,
            Field(description="Repository files that would make the note wrong if they changed."),
        ] = None,
        cwd: Annotated[
            str | None,
            Field(description="Absolute path of the repository; needed for scope=project."),
        ] = None,
    ) -> str:
        services = cache.get()
        workspace, _ = workspace_for_server(cwd, guess=guess_workspace)
        if workspace is None and (scope == "project" or code_refs):
            raise ToolError("Pass cwd=<absolute repository path> with scope=project or code_refs.")
        fields = {"title": title, "kind": kind, "code_refs": code_refs, "by": _client(ctx)}
        try:
            if mode != "create":
                doc = _change(
                    services,
                    services.vault.find(path, to_change=True),
                    mode=mode,
                    content=content,
                    find=find,
                    section=section,
                    summary=summary,
                    scope=scope,
                    add_tags=tags,
                    workspace=workspace,
                    **fields,
                )
                return _changed(doc, services)
            missing = [
                name
                for name, value in (("summary", summary), ("content", content))
                if not (value or "").strip()
            ]
            if missing and not services.vault.exists(path):
                raise ValueError(f"A new note needs {' and '.join(missing)}.")
            doc, similar = add_note(
                services.vault,
                services.index,
                path,
                body=content,
                summary=summary or "",
                scope=scope or "global",
                tags=tags,
                workspace=workspace,
                **fields,
            )
        except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
            raise _explained(exc) from exc
        text = f"Created `{doc.path}` ({_place(doc, workspace)})."
        if similar:
            text += (
                f" Similar notes: {', '.join(hit.path for hit in similar)}. If one covers this "
                "already, tell the user that both should be merged."
            )
        return text

    @server.tool(
        name="vote_kb",
        title="Kovara: Rate Knowledge Note",
        description=(
            "Rate a Kovara note after checking it in your work: up if it was right, down if it was "
            "wrong or outdated. resolve settles earlier downvotes once you corrected the note. "
            "Changes no text."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
        ),
        structured_output=False,
    )
    def vote_kb(
        ctx: Context,
        path: Annotated[str, Field(description="Path that search_kb or read_kb returned.")],
        direction: Literal["up", "down", "resolve"],
        reason: Annotated[str, Field(description="What you checked and found.")],
    ) -> str:
        votes, by = cache.get().votes, _client(ctx)
        try:
            exact = cache.get().vault.find(path, to_change=True)
            if direction == "resolve":
                doc, event = votes.resolve(exact, reason=reason, by=by)
            else:
                doc, event = votes.vote(exact, direction, reason=reason, by=by)
        except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
            raise _explained(exc) from exc
        done = "Already counted" if event.repeated else "Recorded"
        return f"{done}: {direction} for `{doc.path}`, now +{doc.votes.up}/-{doc.votes.down}."


def _place(doc: KnowledgeDoc, workspace: WorkspaceIdentity | None) -> str:
    if doc.scope == "global":
        return "global"
    repos = ", ".join(doc.applies_to) or (workspace and (workspace.git_root or workspace.cwd))
    return f"project note of {repos}"


def _changed(doc: KnowledgeDoc, services: Services) -> str:
    text = f"Changed `{doc.path}`."
    if doc.votes.down and (reasons := services.votes.assess(doc).reasons):
        text += (
            f" Open downvote: {reasons[0]!r}. If the note is right now, call "
            f"vote_kb(path={doc.path!r}, direction='resolve', reason=...)."
        )
    return text
