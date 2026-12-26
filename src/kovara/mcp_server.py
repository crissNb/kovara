"""Kovara MCP server exposing exactly two read-only tools: `search_kb` and `read_kb`."""

from __future__ import annotations

import os
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from kovara import __version__
from kovara.config import KovaraConfig
from kovara.index import SearchIndex
from kovara.markdown import extract_sections
from kovara.vault import DocNotFoundError, Vault
from kovara.voting import VoteStore

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)


def _match_section(raw_markdown: str, title: str, query: str):
    sections = extract_sections(raw_markdown, fallback_title=title)
    if not sections:
        return None
    q = query.strip().lower().replace("_", " ").replace("-", " ")
    # 1. Exact heading match
    for sec in sections:
        h = sec.heading.strip().lower().replace("_", " ").replace("-", " ")
        if h == q:
            return sec
    # 2. Substring match in heading or breadcrumb
    for sec in sections:
        h = sec.heading.strip().lower().replace("_", " ").replace("-", " ")
        b = sec.breadcrumb.strip().lower().replace("_", " ").replace("-", " ")
        if q in h or q in b:
            return sec
    return None


def create_mcp_server(config: KovaraConfig | None = None) -> MCPServer:
    """Create a Kovara MCPServer instance bound to cached singleton services."""
    server = MCPServer(
        name="kovara",
        version=__version__,
        instructions=(
            "Kovara is a shared Markdown knowledge base across coding agents. "
            "Use search_kb (pass cwd when inside a repo) to find relevant notes and "
            "read_kb (supports outline=true, section, or line ranges for large notes) to read them. "
            "Use kovara-cli for directory browsing, graph traversal, voting, and adding new notes."
        ),
    )

    state: dict[str, object] = {
        "cfg": None,
        "cfg_mtime": None,
        "vault": None,
        "index": None,
        "votes": None,
    }

    def _services() -> tuple[Vault, SearchIndex, VoteStore]:
        cfg = config or KovaraConfig.load()
        cfg_mtime = cfg.config_path.stat().st_mtime_ns if cfg.config_path.is_file() else None
        if (
            state["vault"] is None
            or state["index"] is None
            or state["cfg_mtime"] != cfg_mtime
            or (config is None and state["cfg"] != cfg)
        ):
            vault = Vault(cfg)
            index = SearchIndex(vault, cfg)
            votes = VoteStore(vault, index)
            state["cfg"] = cfg
            state["cfg_mtime"] = cfg_mtime
            state["vault"] = vault
            state["index"] = index
            state["votes"] = votes
        return state["vault"], state["index"], state["votes"]  # type: ignore[return-value]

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
            flags: list[str] = []
            if hit.superseded_by:
                flags.append(f"superseded-by:{hit.superseded_by}")
            if hit.needs_review:
                flags.append("needs-review")
            elif hit.disputed:
                flags.append("disputed")
            if hit.match_reason == "graph_1hop":
                flags.append("via-graph")
            flag_str = (" [" + ", ".join(flags) + "]") if flags else ""
            repo_str = (
                f", repo={hit.origin_repo}"
                if hit.scope == "project" and hit.origin_repo
                else ""
            )
            tags = f" tags=[{', '.join(hit.tags)}]" if hit.tags else ""
            lines.append(
                f"{idx}. `{hit.path}` — **{hit.title}** "
                f"(score={hit.score:.2f}, scope={hit.scope}{repo_str}, "
                f"votes={votes}{flag_str}, relations={hit.relation_count}{tags})"
            )
            if hit.section_breadcrumb and hit.section_lines:
                s_start, s_end = hit.section_lines
                lines.append(f"   § {hit.section_breadcrumb} (L{s_start}-L{s_end})")
            if hit.snippet:
                lines.append(f"   {hit.snippet}")
        return "\n".join(lines)

    @server.tool(
        name="read_kb",
        description=(
            "Read a Markdown knowledge document from Kovara by its vault-relative path or "
            "unambiguous note stem. For large notes, pass outline=true to inspect headings, "
            "section='Heading' to read one section, or start_line/max_lines to slice."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def read_kb(
        path: Annotated[
            str,
            Field(
                description=(
                    "Vault-relative path or unambiguous stem, e.g. 'python/uv-guide.md' or 'uv-guide'."
                )
            ),
        ],
        outline: Annotated[
            bool,
            Field(description="Return metadata and heading table of contents instead of full body."),
        ] = False,
        section: Annotated[
            str | None,
            Field(description="Read only the Markdown section matching this heading name."),
        ] = None,
        start_line: Annotated[
            int | None,
            Field(ge=1, description="1-indexed start line for partial reads."),
        ] = None,
        max_lines: Annotated[
            int | None,
            Field(ge=1, le=1000, description="Maximum lines to return from start_line."),
        ] = None,
    ) -> str:
        vault, index, vote_store = _services()
        try:
            resolved_path, candidates = vault.resolve_ref(path)
        except ValueError as exc:
            return f"Invalid knowledge path: {exc}"

        if resolved_path is None:
            if candidates:
                cand_list = "\n".join(f"  - `{c}`" for c in candidates)
                return (
                    f"Knowledge document not found (or ambiguous): {path!r}. "
                    f"Closest candidates:\n{cand_list}"
                )
            return (
                f"Knowledge document not found: {path!r}. "
                "Use search_kb or `kovara-cli ls` to find valid paths."
            )

        try:
            doc = vault.read(resolved_path)
        except DocNotFoundError:
            return f"Knowledge document not found: {resolved_path!r}."

        adj = vault.adjacent(doc.path)
        out_edges, in_edges = index.get_indexed_edges(doc.path)

        # Build top-of-document warning banners for trust & supersession governance
        warnings: list[str] = []
        superseded_by = [e["source"] for e in in_edges if e["type"] == "supersedes"]
        if superseded_by:
            warnings.append(f"> [!WARNING] Superseded by: {', '.join(superseded_by)}")
        contradictions = [
            e["target"] for e in out_edges if e["type"] == "contradicts" and e["target_exists"]
        ] + [e["source"] for e in in_edges if e["type"] == "contradicts"]
        if contradictions:
            warnings.append(
                f"> [!WARNING] Contradicts: {', '.join(dict.fromkeys(contradictions))}"
            )
        if doc.votes.needs_review or doc.votes.disputed:
            recent_down = [
                ev.reason
                for ev in vote_store.history(doc.path, limit=5)
                if ev.direction == "down" and ev.reason
            ]
            reason_tail = f" — latest reason: {recent_down[0]!r}" if recent_down else ""
            label = "Needs review" if doc.votes.needs_review else "Disputed"
            warnings.append(
                f"> [!CAUTION] {label} (+{doc.votes.up}/-{doc.votes.down}){reason_tail}"
            )

        raw_lines = doc.raw.rstrip("\n").splitlines()
        total_lines = len(raw_lines)
        hint_line = ""

        if outline:
            sections = extract_sections(doc.raw, fallback_title=doc.title)
            toc_lines = [f"# {doc.title}"]
            if doc.summary:
                toc_lines.append(doc.summary)
            toc_lines.append("")
            toc_lines.append(f"Outline ({total_lines} lines):")
            for sec in sections:
                indent = "  " * max(0, sec.level - 1)
                toc_lines.append(
                    f"{indent}- {'#' * sec.level} {sec.heading} (L{sec.start_line}-L{sec.end_line})"
                )
            content_text = "\n".join(toc_lines)
        elif section:
            matched = _match_section(doc.raw, doc.title, section)
            if matched is None:
                sections = extract_sections(doc.raw, fallback_title=doc.title)
                avail = ", ".join(s.heading for s in sections) or "(no headings)"
                content_text = (
                    f"Section {section!r} not found in `{doc.path}`. "
                    f"Available headings: {avail}"
                )
            else:
                sliced = raw_lines[matched.start_line - 1 : matched.end_line]
                content_text = (
                    f"<!-- {doc.path} § {matched.breadcrumb} "
                    f"(L{matched.start_line}-L{matched.end_line}/{total_lines}) -->\n"
                    + "\n".join(sliced)
                )
        elif start_line is not None or max_lines is not None:
            s_idx = max(0, (start_line or 1) - 1)
            e_idx = min(total_lines, s_idx + max_lines) if max_lines else total_lines
            sliced = raw_lines[s_idx:e_idx]
            content_text = (
                f"<!-- {doc.path} (L{s_idx + 1}-L{e_idx}/{total_lines}) -->\n"
                + "\n".join(sliced)
            )
        else:
            content_text = doc.raw.rstrip("\n")
            if total_lines > 300:
                hint_line = (
                    f"tip: long note ({total_lines} lines); use outline=true or section=... "
                    "for targeted reads."
                )

        votes_str = f"+{doc.votes.up}/-{doc.votes.down}" if doc.votes.total else "0"
        review = (
            " [needs-review]"
            if doc.votes.needs_review
            else (" [disputed]" if doc.votes.disputed else "")
        )
        pinned_str = " | pinned" if doc.pinned else ""

        footer = [
            "",
            "---",
            f"kovara: path={doc.path} | scope={doc.scope}{pinned_str} | votes={votes_str}{review}",
        ]
        if hint_line:
            footer.append(hint_line)
        if adj.same_dir:
            sibs = ", ".join(e.path for e in adj.same_dir[:4])
            extra = f" (+{len(adj.same_dir) - 4} more)" if len(adj.same_dir) > 4 else ""
            footer.append(f"adjacent: {sibs}{extra}")
        if out_edges or in_edges:
            out_s = ", ".join(f"{e['type']}->{e['target']}" for e in out_edges[:4])
            in_s = ", ".join(f"{e['source']}->{e['type']}" for e in in_edges[:4])
            parts = []
            if out_s:
                parts.append(f"out=[{out_s}]")
            if in_s:
                parts.append(f"in=[{in_s}]")
            footer.append(f"relations: {' | '.join(parts)}")

        prefix = ("\n".join(warnings) + "\n\n") if warnings else ""
        return prefix + content_text + "\n" + "\n".join(footer)

    return server


def main() -> None:
    """Entry point for `kovara-mcp` stdio MCP server."""
    server = create_mcp_server()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
