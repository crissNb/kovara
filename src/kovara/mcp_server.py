"""Kovara MCP server exposing exactly two read-only tools: `search_kb` and `read_kb`."""

from __future__ import annotations

import os
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from kovara import __version__
from kovara.config import KovaraConfig
from kovara.graph import KnowledgeGraph
from kovara.index import SearchIndex
from kovara.vault import DocNotFoundError, Vault

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)


def create_mcp_server(config: KovaraConfig | None = None) -> MCPServer:
    """Create a Kovara MCPServer instance bound to the given (or default) config."""
    server = MCPServer(
        name="kovara",
        version=__version__,
        instructions=(
            "Kovara is a shared Markdown knowledge base across coding agents. "
            "Use search_kb (pass cwd when inside a repo) to find relevant notes and "
            "read_kb to read them. Use kovara-cli for directory browsing, graph traversal, "
            "voting, and adding new notes."
        ),
    )

    def _services() -> tuple[Vault, SearchIndex, KnowledgeGraph]:
        cfg = config or KovaraConfig.load()
        vault = Vault(cfg)
        index = SearchIndex(vault, cfg)
        graph = KnowledgeGraph(vault)
        return vault, index, graph

    @server.tool(
        name="search_kb",
        description=(
            "Search the shared Kovara knowledge base and return ranked Markdown note paths. "
            "Pass cwd (your active workspace directory) so project-scoped notes match the "
            "current repo while global preferences and cross-repo know-how remain visible."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def search_kb(
        query: Annotated[str, Field(description="Search keywords or natural-language question.")],
        cwd: Annotated[
            str | None,
            Field(
                description=(
                    "Active working directory path for project scoping. "
                    "Omit to fall back to KOVARA_CWD or server cwd."
                )
            ),
        ] = None,
        limit: Annotated[
            int, Field(ge=1, le=25, description="Maximum ranked results to return.")
        ] = 8,
        include_all_projects: Annotated[
            bool,
            Field(
                description="Set true to also search project-scoped notes from other repositories."
            ),
        ] = False,
    ) -> str:
        _, index, _ = _services()
        effective_cwd = cwd or os.environ.get("KOVARA_CWD") or os.getcwd()
        hits = index.search(
            query,
            cwd=effective_cwd,
            limit=limit,
            include_all_projects=include_all_projects,
        )
        if not hits:
            return (
                f"No matching knowledge documents found for {query!r}. "
                "Try broader terms, set include_all_projects=true, or browse with `kovara-cli tree`."
            )

        lines: list[str] = [f"Found {len(hits)} ranked result(s):"]
        for idx, hit in enumerate(hits, start=1):
            votes = f"+{hit.votes.up}/-{hit.votes.down}" if hit.votes.total else "0"
            review = " [needs-review]" if hit.needs_review else ""
            tags = f" tags=[{', '.join(hit.tags)}]" if hit.tags else ""
            lines.append(
                f"{idx}. `{hit.path}` — **{hit.title}** "
                f"(score={hit.score:.2f}, scope={hit.scope}, votes={votes}{review}, "
                f"relations={hit.relation_count}{tags})"
            )
            if hit.snippet:
                lines.append(f"   {hit.snippet}")
        return "\n".join(lines)

    @server.tool(
        name="read_kb",
        description=(
            "Read a Markdown knowledge document from Kovara by its vault-relative path "
            "(with or without the .md suffix)."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def read_kb(
        path: Annotated[
            str,
            Field(description="Vault-relative path of the knowledge note, e.g. 'python/uv-guide.md'."),
        ],
    ) -> str:
        vault, _, graph = _services()
        try:
            doc = vault.read(path)
        except DocNotFoundError:
            return (
                f"Knowledge document not found: {path!r}. "
                "Use search_kb or `kovara-cli ls` to find valid paths."
            )
        except ValueError as exc:
            return f"Invalid knowledge path: {exc}"

        adj = vault.adjacent(doc.path)
        rels = graph.relations_for(doc.path, depth=1)

        votes = f"+{doc.votes.up}/-{doc.votes.down}" if doc.votes.total else "0"
        review = " [needs-review]" if doc.votes.needs_review else ""

        footer = [
            "",
            "---",
            f"kovara: path={doc.path} | scope={doc.scope} | votes={votes}{review}",
        ]
        if adj.same_dir:
            sibs = ", ".join(e.path for e in adj.same_dir[:4])
            extra = f" (+{len(adj.same_dir) - 4} more)" if len(adj.same_dir) > 4 else ""
            footer.append(f"adjacent: {sibs}{extra}")
        if rels.outgoing or rels.incoming:
            out_s = ", ".join(f"{e.type}->{e.target}" for e in rels.outgoing[:4])
            in_s = ", ".join(f"{e.source}->{e.type}" for e in rels.incoming[:4])
            parts = []
            if out_s:
                parts.append(f"out=[{out_s}]")
            if in_s:
                parts.append(f"in=[{in_s}]")
            footer.append(f"relations: {' | '.join(parts)}")

        return doc.raw.rstrip("\n") + "\n" + "\n".join(footer)

    return server


def main() -> None:
    """Entry point for `kovara-mcp` stdio MCP server."""
    server = create_mcp_server()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
