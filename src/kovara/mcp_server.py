"""Kovara MCP server: `search_kb` and `read_kb`, and on request two tools that write."""

from __future__ import annotations

import argparse
import base64
import os
from importlib import resources
from typing import Annotated

from mcp.server.caching import CacheHint
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import Icon, ToolAnnotations
from pydantic import Field

from kovara import __version__
from kovara.config import KovaraConfig
from kovara.lifecycle import is_stale
from kovara.mcp_app import graph_app
from kovara.mcp_context import add_context
from kovara.mcp_writing import add_write_tools
from kovara.models import KnowledgeDoc, RelationEdgeInfo, Scope, SearchHit
from kovara.reading import (
    line_range,
    readable_text,
    section_text,
    shorten_list,
    trust_warnings,
)
from kovara.reading import outline as outline_of
from kovara.services import ServiceCache
from kovara.team import TeamNotes
from kovara.vault import DocNotFoundError
from kovara.workspace import workspace_for_server

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
_INSTRUCTIONS = (
    "Kovara holds what earlier sessions learned: user preferences, repo conventions, decisions and "
    "pitfalls. Call search_kb before non-trivial work and when something fails unexpectedly, then "
    "read_kb the notes that fit. A warning at the top of a note means: verify it before relying on "
    "it. When your work shows that a note is right or wrong, rate it before you finish, as part of "
    "using it: "
)
_WITH_CLI = (
    "`kovara-cli vote up|down PATH --reason WHY`. A vote changes no text. To save a "
    "lesson, use the using-kovara-knowledge skill, or run `kovara-cli --help`."
)
_WITH_WRITE_TOOLS = "call vote_kb. To save a lesson, call upsert_kb."


def _is_set(variable: str) -> bool:
    return os.environ.get(variable, "").strip().lower() in {"1", "true", "yes"}


def _icon() -> Icon:
    svg = resources.files("kovara").joinpath("assets/logo.svg").read_bytes()
    return Icon(
        src=f"data:image/svg+xml;base64,{base64.b64encode(svg).decode()}",
        mime_type="image/svg+xml",
        sizes=["any"],
    )


def _verified(day: str | None, stale: bool) -> str:
    return f"verified={day[:10] if day else 'never'}{' [stale]' if stale else ''}"


def _describe_hit(position: int, hit: SearchHit) -> list[str]:
    flags: list[str] = []
    if hit.superseded_by:
        flags.append(f"superseded-by:{hit.superseded_by}")
    elif hit.inactive:
        flags.append(hit.inactive)
    if hit.needs_review:
        flags.append("needs-review")
    elif hit.disputed:
        flags.append("disputed")
    flags += [f"contradicts:{path}" for path in hit.contradicted_by]
    if hit.retrieval_source == "linked":
        flags.append(f"linked-from:{hit.linked_from}")
    elif hit.retrieval_source == "replacement":
        flags.append(f"replaces:{hit.linked_from}")

    repo = f" {hit.origin_repo}" if hit.scope == "project" and hit.origin_repo else ""
    details = [
        f"score={hit.score:.2f}",
        "scope=team" if hit.team else f"scope={hit.scope}{repo}",
        _verified(hit.verified_at or hit.updated_at, hit.stale),
    ]
    if hit.kind:
        details.insert(1, f"kind={hit.kind}")
    if hit.votes.total:
        details.append(f"votes=+{hit.votes.up}/-{hit.votes.down}")
    if hit.relation_count:
        details.append(f"relations={hit.relation_count}")
    if hit.tags:
        details.append(f"tags={','.join(hit.tags)}")
    lines = [
        f"{position}. `{hit.path}` — **{hit.title}** ({', '.join(details)})"
        + (f" [{', '.join(flags)}]" if flags else "")
    ]
    if hit.section_breadcrumb and hit.section_lines:
        lines.append(f"   § {hit.section_breadcrumb} (L{hit.section_lines[0]}-L{hit.section_lines[1]})")
    if hit.snippet:
        lines.append(f"   {hit.snippet}")
    return lines


def _footer(
    doc: KnowledgeDoc,
    siblings: list[str],
    outgoing: list[RelationEdgeInfo],
    incoming: list[RelationEdgeInfo],
    grace_days: int,
) -> list[str]:
    facts = [f"path={doc.path}", f"scope={doc.scope}"]
    if doc.kind:
        facts.append(f"kind={doc.kind}")
    if doc.pinned:
        facts.append("pinned")
    if doc.tags:
        facts.append(f"tags={','.join(doc.tags)}")
    votes = f"+{doc.votes.up}/-{doc.votes.down}" if doc.votes.total else "0"
    facts.append(f"votes={votes}")
    facts.append(_verified(doc.verified_at or doc.updated_at, is_stale(doc, grace_days)))
    lines = ["", "---", f"kovara: {' | '.join(facts)}"]
    if siblings:
        lines.append(f"adjacent: {shorten_list(siblings)}")
    targets = shorten_list([f"{e.type}->{e.target}" for e in outgoing])
    sources = shorten_list([f"{e.source}->{e.type}" for e in incoming])
    parts = [f"out=[{targets}]"] if targets else []
    parts += [f"in=[{sources}]"] if sources else []
    if parts:
        lines.append(f"relations: {' | '.join(parts)}")
    return lines


def create_mcp_server(
    config: KovaraConfig | None = None,
    *,
    writable: bool | None = None,
    app: bool | None = None,
    shared: bool = False,
) -> MCPServer:
    """Create the server.

    ``writable`` adds upsert_kb and vote_kb, ``app`` adds explore_kb with its page. If they are
    None, KOVARA_MCP_WRITABLE and KOVARA_MCP_APP decide. ``shared`` means that several clients use
    this process, so its own folder says nothing about theirs.
    """
    writable = _is_set("KOVARA_MCP_WRITABLE") if writable is None else writable
    app = _is_set("KOVARA_MCP_APP") if app is None else app
    # The tool list only changes with the installed version, and is the same for everyone
    unchanging = CacheHint(ttl_ms=3_600_000, scope="public")
    cache = ServiceCache(config)
    server = MCPServer(
        name="kovara",
        title="Kovara",
        version=__version__,
        website_url="https://github.com/crissNb/kovara",
        icons=[_icon()],
        cache_hints={"tools/list": unchanging, "server/discover": unchanging},
        instructions=_INSTRUCTIONS + (_WITH_WRITE_TOOLS if writable else _WITH_CLI),
        extensions=[graph_app(cache, guess_workspace=not shared)] if app else None,
    )

    @server.tool(
        name="search_kb",
        title="Kovara: Search Knowledge Base",
        description=(
            "Search Kovara notes (user preferences, repo conventions, and technical know-how). "
            "Returns ranked paths with the best matching section, a snippet, and warnings such as "
            "stale, needs-review or contradicts; open them with read_kb. Pass cwd (absolute "
            "workspace path) when working in a repo, or its project notes may be missing. "
            "Not for searching workspace source files."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
        structured_output=False,
    )
    def search_kb(
        query: Annotated[
            str,
            Field(
                description=(
                    "2-6 focused keywords or an identifier (e.g. 'sqlite wal timeout'). "
                    "\"Quoted phrases\" are required and -word excludes."
                )
            ),
        ],
        cwd: Annotated[
            str | None,
            Field(description="Absolute path of the active repo or workspace; never '.'."),
        ] = None,
        limit: Annotated[int, Field(ge=1, le=25, description="Maximum number of results.")] = 8,
        directory: Annotated[
            str, Field(description="Only notes in this vault folder (e.g. 'databases').")
        ] = "",
        tag: Annotated[str | None, Field(description="Only notes with this tag.")] = None,
        scope: Annotated[
            Scope | None, Field(description="Only 'global' or only 'project' notes.")
        ] = None,
        since: Annotated[
            str | None, Field(description="Only notes updated on or after this day (YYYY-MM-DD).")
        ] = None,
        include_all_projects: Annotated[
            bool,
            Field(description="Also search project notes of other repos (after a scoped miss)."),
        ] = False,
        include_superseded: Annotated[
            bool,
            Field(
                description=(
                    "Also return superseded, expired, retracted and archived notes "
                    "(for questions about history)."
                )
            ),
        ] = False,
    ) -> str:
        workspace, guessed = workspace_for_server(cwd, guess=not shared)
        services = cache.get()
        team = TeamNotes(services.config)
        try:
            found = team.search(
                services,
                query,
                workspace=workspace,
                limit=limit,
                directory=directory,
                tag=tag,
                scope_filter=scope,
                since=since,
                include_all_projects=include_all_projects,
                include_superseded=include_superseded,
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

        hits = found.hits
        notice = f"\n{notice}" if (notice := team.notice(workspace)) else ""
        if workspace is None:
            place = "no workspace, so project notes are hidden; pass cwd=<absolute repo path>"
        else:
            place = f"workspace {workspace.repo or workspace.git_root or workspace.cwd}"
            if guessed:
                place += " is the server's own folder; pass cwd if you work elsewhere"
        if not hits:
            return (
                f"No matching notes for {query!r} ({place}). Try other or fewer keywords, or "
                f"include_all_projects=true.{notice}"
            )
        lines = [f"{len(hits)} result(s) ({place}):"]
        for position, hit in enumerate(hits, start=1):
            lines += _describe_hit(position, hit)
        lines += [f"About `{folder}/`: {summary}" for folder, summary in found.folders.items()]
        return "\n".join(lines) + notice

    @server.tool(
        name="read_kb",
        title="Kovara: Read Knowledge Note",
        description=(
            "Read a Kovara note by the path (or unambiguous filename stem) that search_kb, a "
            "read_kb footer, or kovara-cli returned. Shows warnings, the text, and related notes. "
            "Long notes are cut after an outline and a preview: continue with section or "
            "start_line, or pass full. If several modes are given, the first of outline, section, "
            "start_line/max_lines, full wins. Not for workspace source files."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
        structured_output=False,
    )
    def read_kb(
        path: Annotated[
            str,
            Field(
                description=(
                    "Note path or stem, e.g. 'python/uv-guide.md' or 'uv-guide'. Never guess paths."
                )
            ),
        ],
        outline: Annotated[
            bool, Field(description="Only the headings with their line ranges.")
        ] = False,
        section: Annotated[
            str | None,
            Field(description="Only the section with this heading (case-insensitive, may be partial)."),
        ] = None,
        start_line: Annotated[
            int | None, Field(ge=1, description="First line to return (1-based file lines).")
        ] = None,
        max_lines: Annotated[
            int | None, Field(ge=1, le=1000, description="Number of lines to return (default 250).")
        ] = None,
        full: Annotated[
            bool, Field(description="The whole file as stored, including YAML frontmatter.")
        ] = False,
    ) -> str:
        services = cache.get()
        workspace = workspace_for_server(None, guess=not shared)[0]
        try:
            team = TeamNotes(services.config).locate(path, workspace)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        if team:
            services, path = team
        try:
            resolved, candidates = services.vault.resolve_ref(path)
        except ValueError as exc:
            raise ToolError(f"Invalid note path: {exc}") from exc
        if resolved is None:
            hint = (
                "Did you mean: " + ", ".join(candidates)
                if candidates
                else "Use search_kb to find notes."
            )
            raise ToolError(f"Note {path!r} not found or ambiguous. {hint}")

        try:
            doc = services.vault.read(resolved)
            if outline:
                text = "\n".join([f"# {doc.title}", doc.summary, "", *outline_of(doc)])
            elif section:
                text = section_text(doc, section)
            elif start_line is not None or max_lines is not None:
                text = line_range(doc, start_line or 1, max_lines)
            elif full or doc.fatal_issue is not None:
                text = doc.raw.rstrip("\n")
            else:
                text = readable_text(doc)
        except (DocNotFoundError, ValueError) as exc:
            raise ToolError(str(exc)) from exc

        services.usage.record("opened", [doc.path])
        outgoing, incoming = services.index.get_indexed_edges(doc.path)
        siblings = [e.path for e in services.vault.adjacent(doc.path).same_dir]
        warnings = trust_warnings(
            doc,
            services.index,
            services.votes,
            outgoing,
            incoming,
            workspace,
        )
        footer = _footer(
            doc, siblings, outgoing, incoming, services.config.freshness.grace_days
        )
        return "\n".join([*warnings, *([""] if warnings else []), text, *footer])

    add_context(server, cache, writable=writable, guess_workspace=not shared)
    if writable:
        add_write_tools(server, cache, guess_workspace=not shared)
    return server


def main(args: list[str] | None = None) -> None:
    """Entry point for `kovara-mcp`."""
    parser = argparse.ArgumentParser(prog="kovara-mcp", description="Kovara MCP server.")
    parser.add_argument(
        "--writable",
        action="store_true",
        default=None,
        help="Also offer upsert_kb and vote_kb, for agents that cannot run kovara-cli.",
    )
    parser.add_argument(
        "--app",
        action="store_true",
        default=None,
        help="Also offer explore_kb, which shows the graph of notes in clients with MCP Apps.",
    )
    parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    parser.add_argument("--host", default="127.0.0.1", help="Only for streamable-http.")
    parser.add_argument("--port", type=int, default=7338, help="Only for streamable-http.")
    parser.add_argument("--version", action="version", version=f"kovara {__version__}")
    options = parser.parse_args(args)
    if options.transport == "stdio":
        create_mcp_server(writable=options.writable, app=options.app).run(transport="stdio")
        return
    from kovara.mcp_http import serve

    serve(
        KovaraConfig.load(),
        host=options.host,
        port=options.port,
        writable=options.writable,
        app=options.app,
    )


if __name__ == "__main__":
    main()
