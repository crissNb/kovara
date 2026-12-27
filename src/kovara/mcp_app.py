"""The graph of notes as an MCP App: a page that the client shows inside the conversation.

https://github.com/modelcontextprotocol/ext-apps/blob/main/specification/2026-01-26/apps.mdx
"""

from __future__ import annotations

from collections import Counter
from importlib import resources
from typing import Annotated, Any

from mcp.server.apps import Apps, client_supports_apps
from mcp.server.mcpserver import Context
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field

from kovara.graph import KnowledgeGraph
from kovara.models import GraphData, KnowledgeDoc
from kovara.services import ServiceCache
from kovara.workspace import doc_matches_workspace, workspace_for_server

MAX_NOTES = 400  # more would neither be readable nor move smoothly
PAGE_URI = "ui://kovara/graph"
_LISTED = 12


def _most_linked(graph: KnowledgeGraph, notes: list[KnowledgeDoc]) -> list[KnowledgeDoc]:
    links = graph.build_graph(flatten=True, notes=notes)
    degree = {node.id: node.degree for node in links.nodes}
    chosen = {n.path for n in sorted(notes, key=lambda n: -degree[n.path])[:MAX_NOTES]}
    return [note for note in notes if note.path in chosen]


def _as_text(data: GraphData, total: int) -> str:
    """What the agent, and people whose client cannot show the page, get to see."""
    notes = [node for node in data.nodes if node.kind == "doc"]
    links = [edge for edge in data.edges if edge.kind == "relation"]
    broken = sum(edge.broken for edge in links)
    count = f"{len(notes)} of {total} notes" if len(notes) < total else f"{total} notes"
    folders = Counter(node.directory.split("/")[0] for node in notes if node.directory)
    top = [f"{name}/ ({n})" for name, n in folders.most_common(_LISTED)]
    degree = Counter(path for edge in links for path in (edge.source, edge.target))
    titles = {node.id: node.label for node in notes}
    linked = [f"- {path} — {titles[path]} ({n})" for path, n in degree.most_common() if path in titles]
    return "\n".join(
        [
            f"{count}, {len(links)} links, {broken} of them to missing notes.",
            *(["Folders: " + ", ".join(top)] if top else []),
            "Most linked notes:" if linked else "No links yet.",
            *linked[:_LISTED],
        ]
    )


def graph_app(cache: ServiceCache, *, guess_workspace: bool) -> Apps:
    app = Apps()
    app.add_html_resource(
        PAGE_URI,
        resources.files("kovara").joinpath("assets/graph-app.html").read_text(encoding="utf-8"),
        name="graph",
        title="Kovara graph",
        description="Interactive map of the notes and the links between them.",
        prefers_border=True,
    )

    @app.tool(
        resource_uri=PAGE_URI,
        name="explore_kb",
        title="Kovara: Show Graph",
        description=(
            "Show the user a map of their Kovara notes and how they link to each other. Only for "
            "when the user wants to see or browse them; to look something up, use search_kb."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
        ),
        structured_output=False,
    )
    def explore_kb(
        ctx: Context[Any],
        directory: Annotated[str, Field(description="Only this folder of the vault.")] = "",
        cwd: Annotated[
            str | None, Field(description="Absolute workspace path; adds its project notes.")
        ] = None,
    ) -> CallToolResult:
        services = cache.get()
        workspace, _ = workspace_for_server(cwd, guess=guess_workspace)
        notes = [
            note
            for note in services.index.list_notes(directory)
            if doc_matches_workspace(note, workspace)[0]
        ]
        if not notes:
            where = f" in {directory}" if directory else ""
            return CallToolResult(content=[TextContent(type="text", text=f"No notes{where}.")])
        shown = notes if len(notes) <= MAX_NOTES else _most_linked(services.graph, notes)
        data = services.graph.build_graph(directory=directory, notes=shown)
        return CallToolResult(
            content=[TextContent(type="text", text=_as_text(data, len(notes)))],
            # Other clients would show all of it to the agent
            structured_content=data.model_dump(mode="json") if client_supports_apps(ctx) else None,
        )

    return app
