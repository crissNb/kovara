"""Kovara MCP server exposing exactly two read-only tools: `search_kb` and `read_kb`."""

from __future__ import annotations

import os
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from kovara import __version__
from kovara.config import KovaraConfig
from kovara.lifecycle import inactive_reason
from kovara.markdown import extract_sections
from kovara.services import ServiceCache
from kovara.vault import DocNotFoundError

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
    q = query.strip().lstrip("#").strip().lower().replace("_", " ").replace("-", " ")
    if not q:
        return None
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
            "Kovara stores user preferences, repo conventions, and technical notes as local "
            "Markdown (not workspace source code). Search it with search_kb before non-trivial "
            "tasks, then read matching notes with read_kb. MCP is read-only; use kovara-cli "
            "to browse, follow links, vote, or write notes."
        ),
    )

    cache = ServiceCache(config)

    @server.tool(
        name="search_kb",
        title="Kovara: Search Knowledge Base",
        description=(
            "Search Kovara notes (user preferences, repo conventions, and technical know-how). "
            "Returns ranked paths, matching sections, snippets, and review/supersession flags "
            "for follow-up via read_kb. Always pass cwd as an absolute workspace path when inside "
            "a repo. Not for searching workspace source files; use kovara-cli to browse, vote, "
            "or write notes."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
        structured_output=False,
    )
    def search_kb(
        query: Annotated[
            str,
            Field(
                description=(
                    "2-6 focused keywords or short phrase (e.g. 'sqlite wal timeout'). "
                    "Avoid full-sentence questions."
                )
            ),
        ],
        cwd: Annotated[
            str | None,
            Field(
                description=(
                    "Absolute path to the active repo or workspace (e.g. '/path/to/repo'). "
                    "Always pass inside a repo; never pass '.'."
                )
            ),
        ] = None,
        limit: Annotated[
            int, Field(ge=1, le=25, description="Max results to return (1-25, default 8).")
        ] = 8,
        include_all_projects: Annotated[
            bool,
            Field(
                description=(
                    "Also search project notes from other repos (default false; enable only "
                    "after a scoped miss or when checking other repos)."
                )
            ),
        ] = False,
        include_superseded: Annotated[
            bool,
            Field(
                description=(
                    "Also return superseded, expired, retracted and archived notes "
                    "(default false; for questions about history)."
                )
            ),
        ] = False,
    ) -> str:
        index = cache.get().index
        cleaned_cwd = (cwd or "").strip()
        if cleaned_cwd in {"", ".", "./", "null", "None"}:
            cleaned_cwd = ""
        effective_cwd = cleaned_cwd or os.environ.get("KOVARA_CWD") or os.getcwd()
        hits = index.search(
            query,
            cwd=effective_cwd,
            limit=limit,
            include_all_projects=include_all_projects,
            include_superseded=include_superseded,
        )
        if not hits:
            scope_note = (
                " Pass your active repo's absolute path as cwd if project notes may apply."
                if not cleaned_cwd and not include_all_projects
                else ""
            )
            return (
                f"No matching knowledge documents found for {query!r}.{scope_note} "
                "Try broader keywords, set include_all_projects=true, or run `kovara-cli tree`."
            )

        lines: list[str] = [f"Found {len(hits)} ranked result(s):"]
        for idx, hit in enumerate(hits, start=1):
            votes = f"+{hit.votes.up}/-{hit.votes.down}" if hit.votes.total else "0"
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
        title="Kovara: Read Knowledge Note",
        description=(
            "Read a Kovara Markdown note by path or filename stem returned by search_kb, a "
            "read_kb footer, or kovara-cli. Returns full Markdown by default with warnings and "
            "adjacent/relation hints. For large notes, use one mode only (precedence: outline > "
            "section > start_line/max_lines). Not for workspace source files."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
        structured_output=False,
    )
    def read_kb(
        path: Annotated[
            str,
            Field(
                description=(
                    "Note path or unambiguous stem from search_kb or a read_kb footer "
                    "(e.g. 'python/uv-guide.md' or 'uv-guide'). Never guess paths."
                )
            ),
        ],
        outline: Annotated[
            bool,
            Field(
                description=(
                    "Return headings with line ranges instead of the note body "
                    "(for large notes; ignores section/start_line/max_lines)."
                )
            ),
        ] = False,
        section: Annotated[
            str | None,
            Field(
                description=(
                    "Heading name without '#' marks to read one section "
                    "(case-insensitive substring match; ignores start_line/max_lines)."
                )
            ),
        ] = None,
        start_line: Annotated[
            int | None,
            Field(
                ge=1,
                description="First line to return (1-based; defaults to 1 if only max_lines is set).",
            ),
        ] = None,
        max_lines: Annotated[
            int | None,
            Field(
                ge=1,
                le=1000,
                description="Max lines to return from start_line (1-1000; omit to read to end).",
            ),
        ] = None,
    ) -> str:
        services = cache.get()
        vault, index, vote_store = services.vault, services.index, services.votes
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
        dependencies = [e["target"] for e in out_edges if e["type"] == "depends_on"]
        outdated = index.outdated_among([doc.path, *dependencies])
        superseded_by = outdated.get(doc.path, "").removeprefix("superseded by ")
        if superseded_by != outdated.get(doc.path, ""):
            warnings.append(f"> [!WARNING] Superseded by: {superseded_by}")
        if reason := inactive_reason(doc):
            warnings.append(f"> [!WARNING] This note is no longer current: {reason}")
        warnings += [
            f"> [!WARNING] Depends on {target}, which is {outdated[target]}"
            for target in dict.fromkeys(dependencies)
            if target in outdated and target != doc.path
        ]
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
