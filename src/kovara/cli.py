"""Command-line interface for Kovara (`kovara-cli` / `kovara`)."""

from __future__ import annotations

import functools
import json
import os
import re
import sqlite3
import sys
import webbrowser
from collections.abc import Callable
from contextvars import ContextVar
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal, NoReturn

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table
from rich.tree import Tree

from kovara import __version__
from kovara.agents import UNKNOWN_AGENT, current_agent
from kovara.authoring import add_note, change_note, title_of
from kovara.config import KovaraConfig
from kovara.git_vault import VaultGitError
from kovara.graph import KnowledgeGraph
from kovara.hooks import HARNESSES, read_stdin, run_hook
from kovara.index import SearchIndex
from kovara.lint import VaultLinter
from kovara.locking import VaultLockTimeout
from kovara.markdown import (
    FrontmatterError,
    edit_hash,
    extract_sections,
    is_folder_note,
    match_section,
    normalize_dir_path,
    normalize_doc_path,
    serialize_markdown,
)
from kovara.models import (
    KnowledgeDoc,
    NoteKind,
    NoteStatus,
    Relation,
    RelationType,
    Scope,
    TreeNode,
    VoteDirection,
    WorkspaceIdentity,
)
from kovara.prime import build_brief
from kovara.reading import outline as heading_outline
from kovara.reading import trust_warnings
from kovara.secret_guard import SecretDetectedError
from kovara.services import Services
from kovara.setup_harness import (
    install_skills_for_harnesses,
    setup_status,
    uninstall_from_harnesses,
)
from kovara.team import TeamNotes
from kovara.usage import UsageLog
from kovara.vault import (
    AmbiguousNoteError,
    DocExistsError,
    DocNotFoundError,
    EditConflictError,
    Vault,
)
from kovara.voting import VoteStore
from kovara.workspace import detect_workspace

app = typer.Typer(
    name="kovara-cli",
    help="Shared Markdown knowledge base CLI for AI coding agents across harnesses.",
    epilog=(
        "Exit codes: 0 ok, 1 other error, 2 wrong usage, 3 note not found or name not unique, "
        "4 note already exists or was changed meanwhile, 5 refused (possible secret or broken "
        "frontmatter). With --json, errors are JSON on stderr."
    ),
    no_args_is_help=True,
)
git_app = typer.Typer(
    name="git",
    help="Opt-in git versioning for the Kovara Markdown vault.",
    no_args_is_help=True,
)
app.add_typer(git_app, name="git")
team_app = typer.Typer(
    help="Notes that a repository shares in its .kovara/ folder.", no_args_is_help=True
)
app.add_typer(team_app, name="team")

console = Console()
err_console = Console(stderr=True)

_By = Annotated[
    str | None,
    typer.Option("--by", help="Who does this (default: the coding agent that runs the command)."),
]
_AllowSecrets = Annotated[
    bool, typer.Option("--allow-secrets", help="Store the note even if it looks like it has a secret.")
]
_VALID_REL_TYPES = {"related", "depends_on", "supersedes", "contradicts", "part_of"}


_on_team_notes = ContextVar("on_team_notes", default=False)
_NOT_FOR_TEAM_NOTES = ("git", "hook", "mcp", "prime", "setup", "team", "web")


def _ctx() -> tuple[KovaraConfig, Vault, SearchIndex, KnowledgeGraph, VoteStore]:
    cfg = KovaraConfig.load()
    if _on_team_notes.get():
        cfg = TeamNotes(cfg).config_for(detect_workspace())
    vault = Vault(cfg)
    index = SearchIndex(vault, cfg)
    graph = KnowledgeGraph(index)
    votes = VoteStore(vault, index)
    return cfg, vault, index, graph, votes


# First match wins, so subclasses come before their base class
_ERRORS: tuple[tuple[type[Exception], str, int], ...] = (
    (AmbiguousNoteError, "AMBIGUOUS", 3),
    (DocNotFoundError, "NOT_FOUND", 3),
    (DocExistsError, "EXISTS", 4),
    (EditConflictError, "CONFLICT", 4),
    (SecretDetectedError, "SECRET_DETECTED", 5),
    (FrontmatterError, "MALFORMED_FRONTMATTER", 5),
    (VaultGitError, "GIT", 1),
    (VaultLockTimeout, "BUSY", 1),
    (sqlite3.Error, "INDEX", 1),
    (OSError, "IO", 1),
    (ValueError, "INVALID", 1),
)


def _fail(exc: Exception, *, as_json: bool) -> NoReturn:
    code, status = next((c, s) for kind, c, s in _ERRORS if isinstance(exc, kind))
    candidates = getattr(exc, "candidates", [])
    if as_json:
        error = {"error": str(exc), "code": code}
        if candidates:
            error["candidates"] = candidates
        typer.echo(json.dumps(error, ensure_ascii=False), err=True)
    else:
        err_console.print(f"[red]Error:[/red] {escape(str(exc))}")
        for candidate in candidates:
            err_console.print(f"  - {escape(candidate)}")
    raise typer.Exit(status) from exc


def _reports_errors(command: Callable[..., None]) -> Callable[..., None]:
    """Turn expected errors of a command into a message (or JSON) and a specific exit code."""

    @functools.wraps(command)
    def run(*args: object, **kwargs: object) -> None:
        try:
            command(*args, **kwargs)
        except tuple(kind for kind, _, _ in _ERRORS) as exc:
            _fail(exc, as_json=bool(kwargs.get("as_json")))

    return run


def _show_version(requested: bool) -> None:
    if requested:
        typer.echo(f"kovara {__version__}")
        raise typer.Exit


@app.callback()
def _main_options(
    context: typer.Context,
    version: Annotated[
        bool,
        typer.Option("--version", callback=_show_version, is_eager=True, help="Show the version."),
    ] = False,
    team: Annotated[
        bool,
        typer.Option(
            "--team", help="Work on the notes in this repository's .kovara/ folder instead."
        ),
    ] = False,
) -> None:
    if team and context.invoked_subcommand in _NOT_FOR_TEAM_NOTES:
        raise typer.BadParameter(f"--team does not work with `{context.invoked_subcommand}`.")
    _on_team_notes.set(team)


def _text_input(value: str | None, file: Path | None = None) -> str | None:
    """Text given directly, from a file, or from stdin if either one is '-'."""
    if file is None and value != "-":
        return value
    if value == "-" or str(file) == "-":
        source, text = "standard input", sys.stdin.read()
    else:
        source, text = str(file), Path(str(file)).read_text(encoding="utf-8")
    if not text.strip():
        raise ValueError(f"No text in {source}; nothing was saved.")
    return text


def _path_or_deleted(vault: Vault, ref: str | None) -> str | None:
    """Path of a note that may be gone by now: its votes and history still exist."""
    return ref and (vault.resolve_ref(ref)[0] or normalize_doc_path(ref))


def _doc_json(doc: KnowledgeDoc) -> dict:
    return doc.model_dump() | {"content_hash": edit_hash(doc.raw)}


def _emit_json(data: object) -> None:
    typer.echo(json.dumps(data, indent=2, ensure_ascii=False))


def _parse_rel_spec(spec: str) -> Relation:
    """Parse ``target`` or ``type:target`` or ``type:target:note`` with strict type checks."""
    raw = spec.strip()
    if ":" in raw:
        parts = raw.split(":", 2)
        candidate_type = parts[0].strip().lower()
        if candidate_type not in _VALID_REL_TYPES:
            valid = ", ".join(sorted(_VALID_REL_TYPES))
            raise ValueError(
                f"Invalid relation type {candidate_type!r} in {spec!r}. Valid types: {valid}"
            )
        target = normalize_doc_path(parts[1].strip())
        note = parts[2].strip() if len(parts) == 3 and parts[2].strip() else None
        return Relation(
            target=target,
            type=candidate_type,  # type: ignore[arg-type]
            note=note,
            source="frontmatter",
        )
    return Relation(target=normalize_doc_path(raw), type="related", source="frontmatter")


def _vote_badge(up: int, down: int) -> str:
    if up == 0 and down == 0:
        return "0"
    return f"+{up}/-{down}"


@app.command("search")
@_reports_errors
def cmd_search(
    query: Annotated[str, typer.Argument(help="Search query.")],
    cwd: Annotated[
        str | None,
        typer.Option("--cwd", help="Working directory for project scoping (defaults to current)."),
    ] = None,
    all_projects: Annotated[
        bool,
        typer.Option("--all-projects", help="Include project-scoped notes from other repos."),
    ] = False,
    include_superseded: Annotated[
        bool,
        typer.Option(
            "--include-superseded",
            help="Include superseded, expired, retracted, and archived notes.",
        ),
    ] = False,
    directory: Annotated[
        str, typer.Option("--dir", help="Filter results to a vault directory prefix.")
    ] = "",
    tag: Annotated[str | None, typer.Option("--tag", help="Filter results by tag.")] = None,
    scope: Annotated[
        Scope | None, typer.Option("--scope", help="Filter to 'global' or 'project'.")
    ] = None,
    kind: Annotated[
        NoteKind | None, typer.Option("--kind", help="Only notes of this kind.")
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Maximum results.")] = 10,
    mode: Annotated[
        str, typer.Option("--mode", help="Search mode: auto, fts, or hybrid.")
    ] = "auto",
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Search by keywords, optional embeddings, links, project scope, votes and freshness."""
    cfg, vault, index, graph, votes = _ctx()
    workspace = detect_workspace(cwd if cwd is not None else Path.cwd())
    team = TeamNotes(cfg)
    found = team.search(
        Services(cfg, vault, index, graph, votes, UsageLog(cfg)),
        query,
        workspace=workspace,
        limit=limit,
        include_all_projects=all_projects,
        include_superseded=include_superseded,
        directory=directory,
        tag=tag,
        scope_filter=scope,
        kind=kind,
        mode=mode,
    )
    hits = found.hits
    if notice := team.notice(workspace):
        err_console.print(f"[yellow]Note:[/yellow] {notice}")

    if as_json:
        _emit_json([h.model_dump() for h in hits])
        return
    if not hits:
        console.print("[dim]No matching knowledge documents found.[/dim]")
        return

    table = Table(show_header=True, header_style="bold")
    table.add_column("Score", justify="right", width=6)
    table.add_column("Path", style="cyan")
    table.add_column("Title")
    table.add_column("Scope", width=8)
    table.add_column("Votes", justify="right", width=8)
    table.add_column("Rels", justify="right", width=5)

    for hit in hits:
        votes_str = _vote_badge(hit.votes.up, hit.votes.down)
        if hit.needs_review:
            votes_str = f"[red]{votes_str} ![/red]"
        title_cell = hit.title
        if hit.superseded_by:
            title_cell += f" [dim](superseded by {hit.superseded_by})[/dim]"
        elif hit.inactive:
            title_cell += f" [dim]({hit.inactive})[/dim]"
        table.add_row(
            f"{hit.score:.2f}",
            hit.path,
            title_cell,
            "team" if hit.team else hit.scope,
            votes_str,
            str(hit.relation_count),
        )
    console.print(table)
    for folder, summary in found.folders.items():
        console.print(f"[dim]About[/dim] [cyan]{folder}/[/cyan][dim]:[/dim] {escape(summary)}")


@app.command("read")
@_reports_errors
def cmd_read(
    path: Annotated[str, typer.Argument(help="Vault-relative knowledge path or unambiguous stem.")],
    raw: Annotated[bool, typer.Option("--raw", help="Print raw Markdown file unchanged.")] = False,
    meta: Annotated[
        bool, typer.Option("--meta", help="Include metadata, adjacent, and relations summary.")
    ] = False,
    outline: Annotated[
        bool, typer.Option("--outline", help="Show heading outline and line spans only.")
    ] = False,
    section: Annotated[
        str | None, typer.Option("--section", help="Read only a matching heading section.")
    ] = None,
    start_line: Annotated[
        int | None, typer.Option("--start-line", min=1, help="1-indexed start line.")
    ] = None,
    max_lines: Annotated[
        int | None,
        typer.Option("--max-lines", min=1, help="Max lines to output from start-line."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Read a note by path or file name: whole, its outline, one section, or some lines."""
    cfg, vault, index, graph, votes = _ctx()
    if located := TeamNotes(cfg).locate(path, detect_workspace()):
        team, path = located
        vault, index, graph, votes = team.vault, team.index, team.graph, team.votes
    doc = vault.read(vault.find(path))
    UsageLog(vault.config).record("opened", [doc.path])
    warnings = trust_warnings(
        doc, index, votes, *index.get_indexed_edges(doc.path), detect_workspace()
    )
    if section is not None and (start_line is not None or max_lines is not None):
        raise typer.BadParameter("Use either --section or --start-line/--max-lines.")

    first, last = 1, len(doc.raw.splitlines())
    if section is not None:
        matched = match_section(doc, section)
        if matched is None:
            headings = [s.heading for s in extract_sections(doc.raw, fallback_title=doc.title)]
            raise ValueError(
                f"Section {section!r} not found in {doc.path}. "
                f"Available headings: {', '.join(headings) or '(none)'}"
            )
        first, last = matched.start_line, matched.end_line
    elif start_line is not None or max_lines is not None:
        first = start_line or 1
        if first > last:
            raise ValueError(f"{doc.path} has {last} lines; line {first} is past the end.")
        last = min(last, first - 1 + (max_lines or last))
    partial = section is not None or start_line is not None or max_lines is not None
    content = "\n".join(doc.raw.splitlines()[first - 1 : last])

    if as_json:
        if partial:
            _emit_json(
                {
                    "path": doc.path,
                    "title": doc.title,
                    "content": content,
                    "lines": [first, last],
                    "total_lines": len(doc.raw.splitlines()),
                    "content_hash": edit_hash(doc.raw),
                    "warnings": warnings,
                }
            )
            return
        payload = _doc_json(doc) | {"warnings": warnings}
        if outline:
            payload["sections"] = [
                s.model_dump() for s in extract_sections(doc.raw, fallback_title=doc.title)
            ]
        if meta:
            payload["adjacent"] = vault.adjacent(doc.path).model_dump()
            payload["relations_resolved"] = graph.relations_for(doc.path, depth=1).model_dump()
        _emit_json(payload)
        return

    for warning in warnings:
        typer.echo(warning, err=True)
    if outline:
        typer.echo(f"# {doc.title} ({doc.path})")
        for line in heading_outline(doc):
            typer.echo(line)
        return

    if partial:
        typer.echo(content)
        return

    if raw:
        typer.echo(doc.raw, nl=False)
        return

    typer.echo(doc.raw.rstrip("\n"))
    if meta:
        adj = vault.adjacent(doc.path)
        rels = graph.relations_for(doc.path, depth=1)
        typer.echo("")
        typer.echo("---")
        typer.echo(
            f"path: {doc.path} | content_hash: {edit_hash(doc.raw)} | scope: {doc.scope} | "
            f"votes: {_vote_badge(doc.votes.up, doc.votes.down)} | "
            f"siblings: {len(adj.same_dir)} | "
            f"relations: {len(rels.outgoing)} out / {len(rels.incoming)} in"
        )


@app.command("ls")
@_reports_errors
def cmd_ls(
    directory: Annotated[str, typer.Argument(help="Vault directory to list.")] = "",
    recursive: Annotated[bool, typer.Option("--recursive", "-r", help="List recursively.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """List directories and knowledge documents in the vault."""
    _, vault, index, _, _ = _ctx()
    if (folder := normalize_dir_path(directory)) and not (vault.root / folder).is_dir():
        raise DocNotFoundError(f"Folder not found: {folder}")
    listing = vault.ls(directory, recursive=recursive, notes=index.list_notes(directory))

    if as_json:
        _emit_json(listing)
        return

    if not listing["directories"] and not listing["docs"]:
        console.print("[dim]Empty directory.[/dim]")
        return

    for d in listing["directories"]:
        console.print(f"[bold blue]{d['path']}/[/bold blue] [dim]({d['doc_count']})[/dim]")
    for doc in listing["docs"]:
        v = doc["votes"]
        flag = " [red][needs-review][/red]" if doc["needs_review"] else ""
        console.print(
            f"  [cyan]{doc['path']}[/cyan]  {doc['title']} "
            f"[dim]({doc['scope']}, {_vote_badge(v['up'], v['down'])})[/dim]{flag}"
        )


@app.command("tree")
@_reports_errors
def cmd_tree(
    directory: Annotated[str, typer.Argument(help="Root vault directory.")] = "",
    depth: Annotated[int | None, typer.Option("--depth", "-d", help="Maximum tree depth.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Display the organic directory hierarchy of the knowledge base."""
    _, vault, index, _, _ = _ctx()
    notes = index.list_notes(directory)
    root = vault.tree(directory, max_depth=depth, notes=notes)
    about = {n.directory: n.summary for n in notes if is_folder_note(n.path) and n.summary}

    if as_json:
        _emit_json(root.model_dump())
        return

    if root.doc_count == 0 and not root.children:
        console.print("[dim]Vault is empty. Add your first note with `kovara-cli add`.[/dim]")
        return

    def _render(rich_node: Tree, node: TreeNode) -> None:
        for child in node.children:
            if child.kind == "directory":
                branch = rich_node.add(
                    f"[bold blue]{child.name}/[/bold blue] [dim]({child.doc_count})[/dim]"
                    + (f" — {escape(about[child.path])}" if child.path in about else "")
                )
                _render(branch, child)
            else:
                v = child.votes
                badge = _vote_badge(v.up, v.down) if v else "0"
                warn = " [red]![/red]" if child.needs_review else ""
                rich_node.add(
                    f"[cyan]{child.name}[/cyan] — {child.title} "
                    f"[dim]({child.scope}, {badge})[/dim]{warn}"
                )

    rt = Tree(f"[bold]{root.name}/[/bold] [dim]({root.doc_count})[/dim]")
    _render(rt, root)
    console.print(rt)


@app.command("adjacent")
@_reports_errors
def cmd_adjacent(
    path: Annotated[str, typer.Argument(help="Target knowledge document path.")],
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Find knowledge documents hierarchically adjacent to a note (same, parent, child dirs)."""
    _, vault, _, _, _ = _ctx()
    adj = vault.adjacent(vault.find(path))

    if as_json:
        _emit_json(adj.model_dump())
        return

    console.print(f"[bold]Adjacent to[/bold] [cyan]{adj.path}[/cyan]")
    for label, group in (
        ("Same directory", adj.same_dir),
        ("Parent directory", adj.parent_dir),
        ("Child directories", adj.child_dirs),
    ):
        console.print(f"\n[bold]{label}:[/bold]")
        if not group:
            console.print("  [dim](none)[/dim]")
            continue
        for item in group:
            console.print(
                f"  [cyan]{item.path}[/cyan] — {item.title} "
                f"[dim]({item.scope}, {_vote_badge(item.votes.up, item.votes.down)})[/dim]"
            )


@app.command("relations")
@_reports_errors
def cmd_relations(
    path: Annotated[str, typer.Argument(help="Target knowledge document path.")],
    depth: Annotated[int, typer.Option("--depth", "-d", help="Graph hop depth (1-4).")] = 1,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Inspect outgoing relations, incoming backlinks, and multi-hop graph connections."""
    _, vault, _, graph, _ = _ctx()
    rels = graph.relations_for(vault.find(path), depth=max(1, min(depth, 4)))

    if as_json:
        _emit_json(rels.model_dump())
        return

    console.print(f"[bold]Relations for[/bold] [cyan]{rels.path}[/cyan]")
    console.print("\n[bold]Outgoing:[/bold]")
    if not rels.outgoing:
        console.print("  [dim](none)[/dim]")
    for e in rels.outgoing:
        status = "" if e.exists else " [red][BROKEN][/red]"
        note_str = f" — {e.note}" if e.note else ""
        title_str = f" ({e.target_title})" if e.target_title else ""
        console.print(f"  --[{e.type}]--> [cyan]{e.target}[/cyan]{title_str}{note_str}{status}")

    console.print("\n[bold]Incoming (backlinks):[/bold]")
    if not rels.incoming:
        console.print("  [dim](none)[/dim]")
    for e in rels.incoming:
        note_str = f" — {e.note}" if e.note else ""
        title_str = f" ({e.source_title})" if e.source_title else ""
        console.print(f"  <--[{e.type}]-- [cyan]{e.source}[/cyan]{title_str}{note_str}")

    if rels.extended:
        console.print(f"\n[bold]Extended (depth <= {depth}):[/bold]")
        for e in rels.extended:
            console.print(
                f"  [dim]hop {e.hop}[/dim] [cyan]{e.source}[/cyan] --[{e.type}]--> "
                f"[cyan]{e.target}[/cyan]"
            )


@app.command("graph")
@_reports_errors
def cmd_graph(
    flatten: Annotated[
        bool, typer.Option("--flatten", help="Omit directory nodes; show flattened knowledge graph.")
    ] = False,
    no_hierarchy: Annotated[
        bool, typer.Option("--no-hierarchy", help="Exclude directory containment edges.")
    ] = False,
    no_relations: Annotated[
        bool, typer.Option("--no-relations", help="Exclude semantic relation edges.")
    ] = False,
    scope: Annotated[
        Scope | None, typer.Option("--scope", help="Filter to 'global' or 'project'.")
    ] = None,
    directory: Annotated[str, typer.Option("--dir", help="Filter to a vault directory.")] = "",
    dot: Annotated[bool, typer.Option("--dot", help="Output Graphviz DOT format.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Export the combined hierarchy and semantic knowledge graph."""
    _, _, _, graph, _ = _ctx()
    data = graph.build_graph(
        flatten=flatten,
        include_hierarchy=not no_hierarchy,
        include_relations=not no_relations,
        scope=scope,
        directory=directory,
    )

    if dot:
        lines = ["digraph kovara {"]
        for node in data.nodes:
            shape = "folder" if node.kind == "directory" else "box"
            label = node.label.replace('"', '\\"')
            style = ", style=dashed" if node.kind == "missing" else ""
            lines.append(f'  "{node.id}" [label="{label}", shape={shape}{style}];')
        for edge in data.edges:
            style = "dashed" if edge.kind == "hierarchy" else "solid"
            lines.append(
                f'  "{edge.source}" -> "{edge.target}" [label="{edge.type}", style={style}];'
            )
        lines.append("}")
        typer.echo("\n".join(lines))
        return

    if as_json:
        _emit_json(data.model_dump())
        return

    doc_nodes = sum(1 for n in data.nodes if n.kind == "doc")
    dir_nodes = sum(1 for n in data.nodes if n.kind == "directory")
    rel_edges = sum(1 for e in data.edges if e.kind == "relation")
    hier_edges = sum(1 for e in data.edges if e.kind == "hierarchy")
    console.print(
        f"Nodes: {doc_nodes} docs, {dir_nodes} directories | "
        f"Edges: {rel_edges} relations, {hier_edges} hierarchy"
    )


def _ingest_impl(
    path: str,
    title: str | None,
    summary: str,
    scope: Scope,
    pinned: bool,
    status: NoteStatus,
    valid_from: str | None,
    valid_until: str | None,
    kind: NoteKind | None,
    tags: list[str] | None,
    aliases: list[str] | None,
    code_refs: list[str] | None,
    rels: list[str] | None,
    applies_to: list[str] | None,
    content: str | None,
    file_path: Path | None,
    cwd: str | None,
    no_origin: bool,
    by: str | None,
    overwrite: bool,
    check_only: bool,
    force_new: bool,
    allow_secrets: bool,
    as_json: bool,
) -> None:
    _, vault, index, _, _ = _ctx()

    if content is not None and file_path is not None:
        raise typer.BadParameter("Use either --content or --file.")
    body = _text_input(content, file_path) or ""

    norm_path = normalize_doc_path(path)
    parsed_rels = [_parse_rel_spec(r) for r in (rels or [])]

    if check_only:
        resolved_title = title_of(norm_path, body, title)
        look_up = {"title": resolved_title, "summary": summary, "tags": tags}
        look_up["cwd"] = cwd or str(Path.cwd())
        similar = (
            []
            if force_new
            else index.find_similar(**look_up, exclude_path=norm_path if overwrite else None)
        )
        neighbours = index.find_neighbours(**look_up, exclude_path=norm_path)
        payload = {
            "path": norm_path,
            "title": resolved_title,
            "exists": vault.exists(norm_path),
            "similar_existing": [s.model_dump() for s in similar],
            "neighbours": [
                {"path": n.path, "title": n.title, "summary": n.summary, "tags": n.tags}
                for n in neighbours
            ],
        }
        if as_json:
            _emit_json(payload)
            return
        if similar:
            console.print("[yellow]Probably covered already (update it instead):[/yellow]")
            for s in similar:
                console.print(f"  [cyan]{s.path}[/cyan] — {s.title} ({s.scope})")
        else:
            console.print("[green]No near-duplicates detected.[/green]")
        if neighbours:
            console.print("Closest notes (update or link them if they overlap):")
            for n in neighbours:
                console.print(f"  [cyan]{n.path}[/cyan] — {n.title}: {n.summary}")
        return

    if code_refs and no_origin:
        raise typer.BadParameter("--code-ref needs the origin, which says what repository it is in.")
    workspace = detect_workspace(cwd or Path.cwd())
    doc, similar = add_note(
        vault,
        index,
        norm_path,
        body=body,
        workspace=workspace,
        with_origin=not no_origin,
        title=title,
        summary=summary,
        scope=scope,
        pinned=pinned,
        status=status,
        valid_from=valid_from,
        valid_until=valid_until,
        kind=kind,
        tags=tags,
        aliases=aliases,
        code_refs=code_refs,
        by=by or current_agent(),
        applies_to=applies_to,
        relations=parsed_rels,
        overwrite=overwrite,
        look_for_similar=not force_new,
        allow_secrets=allow_secrets,
    )
    if as_json:
        out = _doc_json(doc)
        if similar:
            out["similar_existing"] = [
                {"path": s.path, "title": s.title, "scope": s.scope} for s in similar
            ]
        _emit_json(out)
        return
    console.print(f"[green]Stored[/green] [cyan]{doc.path}[/cyan] ({doc.scope})")
    if similar:
        sim_paths = ", ".join(s.path for s in similar)
        err_console.print(
            f"[yellow]Note:[/yellow] Similar existing note(s) detected: {sim_paths} "
            "(consider cross-linking or consolidating)."
        )


@app.command("add")
@_reports_errors
def cmd_add(
    path: Annotated[str, typer.Argument(help="Vault-relative path (dirs created automatically).")],
    title: Annotated[str | None, typer.Option("--title", "-t", help="Document title.")] = None,
    summary: Annotated[str, typer.Option("--summary", "-s", help="One-sentence summary.")] = "",
    scope: Annotated[
        Scope, typer.Option("--scope", help="Visibility scope: 'global' or 'project'.")
    ] = "global",
    pinned: Annotated[
        bool, typer.Option("--pinned", help="Exempt from freshness decay (e.g. user preferences).")
    ] = False,
    status: Annotated[
        NoteStatus, typer.Option("--status", help="active, superseded, retracted, or archived.")
    ] = "active",
    valid_from: Annotated[
        str | None, typer.Option("--valid-from", help="First day the note applies (YYYY-MM-DD).")
    ] = None,
    valid_until: Annotated[
        str | None, typer.Option("--valid-until", help="Last day the note applies (YYYY-MM-DD).")
    ] = None,
    kind: Annotated[
        NoteKind | None,
        typer.Option("--kind", help="What the note holds; preferences, decisions and conventions stay fresh for longer."),
    ] = None,
    tag: Annotated[list[str] | None, typer.Option("--tag", help="Tag (repeatable).")] = None,
    alias: Annotated[
        list[str] | None,
        typer.Option("--alias", help="Another name people search for (repeatable)."),
    ] = None,
    code_ref: Annotated[
        list[str] | None,
        typer.Option(
            "--code-ref",
            help="File the note describes; Kovara warns once it changes (repeatable).",
        ),
    ] = None,
    rel: Annotated[
        list[str] | None,
        typer.Option("--rel", help="Relation: 'target' or 'type:target[:note]' (repeatable)."),
    ] = None,
    applies_to: Annotated[
        list[str] | None,
        typer.Option("--applies-to", help="Repo slug for project scope (repeatable)."),
    ] = None,
    content: Annotated[
        str | None, typer.Option("--content", "-c", help="Markdown body text, or '-' for stdin.")
    ] = None,
    file: Annotated[
        Path | None, typer.Option("--file", "-f", help="Read body from file or '-' for stdin.")
    ] = None,
    cwd: Annotated[
        str | None, typer.Option("--cwd", help="Origin workspace directory (defaults to cwd).")
    ] = None,
    no_origin: Annotated[
        bool, typer.Option("--no-origin", help="Do not attach auto-detected origin metadata.")
    ] = False,
    by: _By = None,
    overwrite: Annotated[
        bool, typer.Option("--overwrite", help="Overwrite if document already exists.")
    ] = False,
    check: Annotated[
        bool, typer.Option("--check", help="Check for near-duplicates without writing.")
    ] = False,
    force_new: Annotated[
        bool, typer.Option("--force-new", help="Skip near-duplicate check.")
    ] = False,
    allow_secrets: _AllowSecrets = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Ingest a new knowledge document into the vault (directories created organically)."""
    _ingest_impl(
        path=path,
        title=title,
        summary=summary,
        scope=scope,
        pinned=pinned,
        status=status,
        valid_from=valid_from,
        valid_until=valid_until,
        kind=kind,
        tags=tag,
        aliases=alias,
        code_refs=code_ref,
        rels=rel,
        applies_to=applies_to,
        content=content,
        file_path=file,
        cwd=cwd,
        no_origin=no_origin,
        by=by,
        overwrite=overwrite,
        check_only=check,
        force_new=force_new,
        allow_secrets=allow_secrets,
        as_json=as_json,
    )


app.command("ingest", help="Alias for `add`.")(cmd_add)


@app.command("update")
@_reports_errors
def cmd_update(
    path: Annotated[str, typer.Argument(help="Existing knowledge document path.")],
    title: Annotated[str | None, typer.Option("--title", "-t", help="Updated title.")] = None,
    summary: Annotated[str | None, typer.Option("--summary", "-s", help="Updated summary.")] = None,
    scope: Annotated[Scope | None, typer.Option("--scope", help="Updated scope.")] = None,
    pinned: Annotated[
        bool | None, typer.Option("--pinned/--no-pinned", help="Toggle freshness-decay exemption.")
    ] = None,
    status: Annotated[
        NoteStatus | None, typer.Option("--status", help="active, superseded, retracted, or archived.")
    ] = None,
    valid_from: Annotated[
        str | None, typer.Option("--valid-from", help="First day the note applies (YYYY-MM-DD).")
    ] = None,
    valid_until: Annotated[
        str | None, typer.Option("--valid-until", help="Last day the note applies (YYYY-MM-DD); '' removes it.")
    ] = None,
    kind: Annotated[
        Literal["", NoteKind] | None,
        typer.Option("--kind", help="What the note holds; '' removes it."),
    ] = None,
    tag: Annotated[
        list[str] | None, typer.Option("--tag", help="Replace ALL tags (repeatable).")
    ] = None,
    add_tag: Annotated[
        list[str] | None, typer.Option("--add-tag", help="Add one tag, keep the rest (repeatable).")
    ] = None,
    remove_tag: Annotated[
        list[str] | None, typer.Option("--remove-tag", help="Remove one tag (repeatable).")
    ] = None,
    alias: Annotated[
        list[str] | None,
        typer.Option("--alias", help="Replace all aliases (repeatable); '' removes them."),
    ] = None,
    code_ref: Annotated[
        list[str] | None,
        typer.Option(
            "--code-ref", help="Replace the files the note describes (repeatable); '' removes them."
        ),
    ] = None,
    applies_to: Annotated[
        list[str] | None, typer.Option("--applies-to", help="Replace applies_to (repeatable).")
    ] = None,
    content: Annotated[
        str | None,
        typer.Option("--content", "-c", help="Replace the body (or --section); '-' for stdin."),
    ] = None,
    append: Annotated[
        str | None,
        typer.Option("--append", help="Add text at the end (or end of --section); '-' for stdin."),
    ] = None,
    file: Annotated[
        Path | None,
        typer.Option("--file", "-f", help="Like --content, from a file or '-' for stdin."),
    ] = None,
    find: Annotated[
        str | None,
        typer.Option("--find", help="Exact text to change; must occur once. Needs --replace."),
    ] = None,
    replace: Annotated[
        str | None, typer.Option("--replace", help="New text for --find; '-' for stdin.")
    ] = None,
    section: Annotated[
        str | None,
        typer.Option("--section", help="Limit the body change to this heading and its subsections."),
    ] = None,
    expected_hash: Annotated[
        str | None,
        typer.Option(
            "--expected-hash",
            help="content_hash from `read --json`; fail if the note was changed since.",
        ),
    ] = None,
    refresh_origin: Annotated[
        bool,
        typer.Option("--refresh-origin", help="Record --cwd as the project this note belongs to."),
    ] = False,
    cwd: Annotated[
        str | None,
        typer.Option("--cwd", help="Repository of the note, for --code-ref and project scope."),
    ] = None,
    by: _By = None,
    allow_secrets: _AllowSecrets = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Change the metadata, the body, or one part of the body of an existing note."""
    _, vault, index, _, votes = _ctx()
    changes = sum(x is not None for x in (content, append, file, find))
    if changes > 1:
        raise typer.BadParameter("Use only one of --content, --file, --append or --find.")
    if (find is None) != (replace is None):
        raise typer.BadParameter("--find and --replace belong together.")
    if section is not None and not changes:
        raise typer.BadParameter("--section needs --content, --file, --append or --find.")

    path = vault.find(path, to_change=True)
    existing = vault.read(path)
    workspace = detect_workspace(cwd)
    if (refresh_origin or scope == "project") and not Path(workspace.cwd).is_dir():
        raise ValueError(f"Not a folder: {workspace.cwd}")

    updated = change_note(
        vault,
        index,
        path,
        refresh_origin=refresh_origin,
        title=title,
        summary=summary,
        body=_text_input(content, file),
        append=_text_input(append),
        find=find,
        replace=_text_input(replace),
        section=section,
        scope=scope,
        pinned=pinned,
        status=status,
        valid_from=valid_from,
        valid_until=valid_until,
        tags=tag,
        add_tags=add_tag,
        remove_tags=remove_tag,
        kind=kind,
        aliases=alias,
        code_refs=code_ref,
        applies_to=applies_to,
        by=by or current_agent(),
        workspace=workspace,
        allow_secrets=allow_secrets,
        expected_hash=expected_hash,
    )
    if as_json:
        _emit_json(_doc_json(updated))
        return
    console.print(f"[green]Updated[/green] [cyan]{updated.path}[/cyan]")
    if updated.votes.down and (reasons := votes.assess(updated).reasons):
        err_console.print(
            f"[yellow]Note:[/yellow] Open downvote: {escape(repr(reasons[0]))}. If the note is "
            f"right now, run: kovara-cli resolve {updated.path}"
        )
    lost = [t for t in existing.tags if t not in updated.tags] if tag is not None else []
    if lost:
        err_console.print(
            f"[yellow]Note:[/yellow] --tag replaced these tags: {', '.join(lost)} "
            "(use --add-tag to keep existing ones)."
        )


@app.command("mv")
@_reports_errors
def cmd_mv(
    src: Annotated[str, typer.Argument(help="Current document path.")],
    dst: Annotated[str, typer.Argument(help="New document path.")],
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Move or rename a document and rewrite all incoming/outgoing links and vote history."""
    _, vault, index, _, _ = _ctx()
    report = vault.move_with_report(vault.find(src, to_change=True), dst)

    moved, rewritten, migrated_votes = (
        report.doc,
        report.rewritten_backlinks,
        report.migrated_votes,
    )
    index.sync(force=False)
    if as_json:
        _emit_json(
            {
                "moved_to": moved.path,
                "rewritten_backlinks": rewritten,
                "migrated_votes": migrated_votes,
            }
        )
        return
    console.print(
        f"[green]Moved[/green] to [cyan]{moved.path}[/cyan] "
        f"[dim](updated {len(rewritten)} backlink file(s), {migrated_votes} vote event(s))[/dim]"
    )


@app.command("rm")
@_reports_errors
def cmd_rm(
    path: Annotated[str, typer.Argument(help="Document path to delete.")],
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Show what would happen without deleting.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Delete a note for good. To clear out old notes, use archive instead: it can be undone.

    Without `kovara-cli git init` nothing brings a deleted note back. Names the notes that still
    link to it, and removes folders that are empty now.
    """
    _, vault, index, graph, _ = _ctx()
    path = vault.find(path, to_change=True)
    backlinks = sorted({edge.source for edge in graph.relations_for(path).incoming})
    if not dry_run:
        vault.delete(path)
        index.sync(force=False)
    if as_json:
        _emit_json({"deleted": path, "broken_backlinks": backlinks, "dry_run": dry_run})
        return
    label = "Would delete" if dry_run else "Deleted"
    console.print(f"[yellow]{label}[/yellow] [cyan]{path}[/cyan]")
    if backlinks:
        err_console.print(
            f"[yellow]Note:[/yellow] These notes link to it, fix them: {', '.join(backlinks)}"
        )


@app.command("merge")
@_reports_errors
def cmd_merge(
    src: Annotated[str, typer.Argument(help="Note to dissolve.")],
    dst: Annotated[str, typer.Argument(help="Note that takes over its text, links and votes.")],
    content: Annotated[
        str | None,
        typer.Option("--content", help="Text to use instead of both texts; '-' for stdin."),
    ] = None,
    summary: Annotated[str | None, typer.Option("--summary", "-s", help="New summary.")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Only show the merged note.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Merge one note into another. By default its text is added as a section at the end."""
    _, vault, index, _, _ = _ctx()
    src, dst = vault.find(src, to_change=True), vault.find(dst, to_change=True)
    was_global = vault.read(src).scope == "global"
    report = vault.merge(
        src, dst, body=_text_input(content), summary=summary, dry_run=dry_run
    )
    if not dry_run:
        index.sync(force=False)
    if as_json:
        _emit_json(
            {
                "merged": src,
                "merged_into": dst,
                "dry_run": dry_run,
                "body": report.doc.body,
                "rewritten_backlinks": report.rewritten_backlinks,
            }
        )
        return
    if dry_run:
        console.print(serialize_markdown(report.doc), markup=False, highlight=False, soft_wrap=True)
    else:
        console.print(
            f"[green]Merged[/green] {src} into [cyan]{dst}[/cyan] "
            f"[dim](updated {len(report.rewritten_backlinks)} linking note(s))[/dim]"
        )
    if was_global and report.doc.scope == "project":
        err_console.print(
            f"[yellow]Note:[/yellow] {src} was for all projects, {dst} is for one. Run "
            f"`kovara-cli update {dst} --scope global` if it holds everywhere."
        )
    if content is None:
        err_console.print(
            "[yellow]Note:[/yellow] Both texts are kept as they were. Use --content for one text "
            "that says each thing once.",
            soft_wrap=True,
        )
    if summary is None:
        fix = f"kovara-cli merge {src} {dst}" if dry_run else f"kovara-cli update {dst}"
        err_console.print(
            f'[yellow]Note:[/yellow] The summary is still "{escape(report.doc.summary)}". If that '
            f'does not cover both notes: `{fix} --summary "<one sentence>"`',
            soft_wrap=True,
        )


@app.command("supersede")
@_reports_errors
def cmd_supersede(
    new: Annotated[str, typer.Argument(help="Note that holds now.")],
    old: Annotated[str, typer.Argument(help="Note that it replaces.")],
    note: Annotated[str | None, typer.Option("--note", help="What changed.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Replace a note but keep it for its history: searches return the new one instead."""
    _, vault, index, _, _ = _ctx()
    old = vault.find(old, to_change=True)
    doc = vault.supersede(vault.find(new, to_change=True), old, note=note)
    index.sync(force=False)
    if as_json:
        _emit_json({"current": doc.path, "superseded": old})
        return
    console.print(f"[green]Superseded[/green] {old} by [cyan]{doc.path}[/cyan]")


@app.command("archive")
@_reports_errors
def cmd_archive(
    paths: Annotated[list[str], typer.Argument(help="Notes to archive.")],
    undo: Annotated[bool, typer.Option("--undo", help="Make archived notes active again.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Take old notes out of search results; --undo brings them back.

    Keep a note that anything still needs, even if it is not this repository: global notes are
    for all projects.
    """
    _, vault, index, _, _ = _ctx()
    found = [vault.find(path, to_change=True) for path in paths]  # all or nothing
    for path in found:
        vault.update(path, status="active" if undo else "archived")
    index.sync(force=False)
    if as_json:
        _emit_json({"restored" if undo else "archived": found})
        return
    done = "Active again" if undo else "Archived"
    console.print(f"[green]{done}:[/green] {', '.join(found)}")


def _since(value: str) -> str:
    """The day meant by "14d", "2w" or a date."""
    if match := re.fullmatch(r"(\d+)([dw])", value.strip()):
        days = int(match[1]) * (7 if match[2] == "w" else 1)
        return (datetime.now(UTC).date() - timedelta(days=days)).isoformat()
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError as exc:
        raise ValueError(f"Not a time span: {value!r}. Use e.g. 14d, 2w or 2026-05-31.") from exc


@app.command("recent")
@_reports_errors
def cmd_recent(
    since: Annotated[str, typer.Option("--since", help="How far back: 14d, 2w, or a date.")] = "14d",
    limit: Annotated[int, typer.Option("--limit", "-n", help="Maximum results.")] = 30,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """List notes that were added or changed lately, newest first."""
    _, vault, index, _, _ = _ctx()
    day = _since(since)
    notes = [n for n in index.list_notes() if (n.updated_at or "")[:10] >= day]
    notes.sort(key=lambda n: n.updated_at or "", reverse=True)
    notes = [vault.read(n.path) for n in notes[:limit]]
    rows = [
        {
            "path": n.path,
            "title": n.title,
            "summary": n.summary,
            "change": "added" if n.created_at == n.updated_at else "changed",
            "date": n.updated_at,
            "author": n.author,
        }
        for n in notes
    ]
    if as_json:
        _emit_json(rows)
        return
    for row in rows:
        by = f" by {row['author']}" if row["change"] == "added" and row["author"] else ""
        console.print(
            f"[dim]{(row['date'] or '')[:10]} {row['change']}{by}[/dim] [cyan]{row['path']}[/cyan] "
            f"{escape(row['summary'] or row['title'])}",
            soft_wrap=True,
        )
    if not rows:
        console.print(f"[dim]No notes were added or changed since {day}.[/dim]")


@app.command("consolidate")
@_reports_errors
def cmd_consolidate(
    plan: Annotated[
        bool, typer.Option("--plan", help="Only show the plan, which is all this command does.")
    ] = True,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """List what to correct, merge, date or archive, most important first. Changes nothing."""
    from kovara.consolidate import make_plan

    _, vault, index, _, votes = _ctx()
    index.sync(force=False)
    found = make_plan(vault, votes)
    if as_json:
        _emit_json(found)
        return
    if not found["steps"]:
        console.print("[green]Nothing to do.[/green]")
        return
    for number, step in enumerate(found["steps"], start=1):
        console.print(
            f"{number}. [bold]{step['action']}[/bold] [cyan]{', '.join(step['paths'])}[/cyan]: "
            f"{escape(step['why'])}",
            soft_wrap=True,
        )
        console.print(f"   {step['command']}", markup=False, highlight=False, soft_wrap=True)
    console.print(f"\n[dim]{escape(found['undo'])}[/dim]", soft_wrap=True)


@app.command("link")
@_reports_errors
def cmd_link(
    src: Annotated[str, typer.Argument(help="Source document path.")],
    target: Annotated[str, typer.Argument(help="Target document path.")],
    rel_type: Annotated[
        RelationType,
        typer.Option(
            "--type",
            "-t",
            help="Relation type: related, depends_on, supersedes, contradicts, part_of.",
        ),
    ] = "related",
    note: Annotated[str | None, typer.Option("--note", help="Short explanation of the link.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Add a typed relation edge between two knowledge documents."""
    _, vault, index, _, _ = _ctx()
    norm_target = vault.find(target, to_change=True)
    doc = vault.add_relation(
        vault.find(src, to_change=True), norm_target, rel_type=rel_type, note=note
    )

    index.sync(force=False)
    if as_json:
        _emit_json(doc.model_dump())
        return
    console.print(
        f"[green]Linked[/green] [cyan]{doc.path}[/cyan] --[{rel_type}]--> [cyan]{norm_target}[/cyan]"
    )


@app.command("unlink")
@_reports_errors
def cmd_unlink(
    src: Annotated[str, typer.Argument(help="Source document path.")],
    target: Annotated[str, typer.Argument(help="Target document path.")],
    rel_type: Annotated[
        str | None, typer.Option("--type", "-t", help="Optional relation type filter.")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Remove a frontmatter relation edge between two documents."""
    _, vault, index, _, _ = _ctx()
    norm_target = _path_or_deleted(vault, target)
    doc = vault.remove_relation(
        vault.find(src, to_change=True), norm_target, rel_type=rel_type
    )

    index.sync(force=False)
    if as_json:
        _emit_json(doc.model_dump())
        return
    console.print(f"[yellow]Unlinked[/yellow] [cyan]{doc.path}[/cyan] -/-> [cyan]{norm_target}[/cyan]")


@app.command("vote")
@_reports_errors
def cmd_vote(
    direction: Annotated[VoteDirection, typer.Argument(help="Vote direction: 'up' or 'down'.")],
    path: Annotated[str, typer.Argument(help="Knowledge document path.")],
    reason: Annotated[
        str | None,
        typer.Option("--reason", "-r", help="Short reason (required for downvotes)."),
    ] = None,
    by: _By = None,
    cwd: Annotated[str | None, typer.Option("--cwd", help="Active workspace directory.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Vote a knowledge document up (valid/useful) or down (wrong/stale/harmful)."""
    _, vault, _, _, votes = _ctx()
    doc, event = votes.vote(
        vault.find(path, to_change=True),
        direction,
        reason=reason,
        by=by or current_agent(),
        cwd=cwd or str(Path.cwd()),
    )

    if as_json:
        _emit_json(
            {
                "path": doc.path,
                "votes": doc.votes.model_dump(),
                "repeated": event.repeated,
                "event": event.model_dump(),
            }
        )
        return
    if event.repeated:
        console.print(
            f"Already counted: {event.by} said this about [cyan]{doc.path}[/cyan] within the last "
            "day, and the text has not changed since."
        )
        return
    color = "green" if direction == "up" else "red"
    console.print(
        f"[{color}]Voted {direction}[/{color}] [cyan]{doc.path}[/cyan] "
        f"-> {_vote_badge(doc.votes.up, doc.votes.down)}"
    )


@app.command("resolve")
@_reports_errors
def cmd_resolve(
    path: Annotated[str, typer.Argument(help="Knowledge document path.")],
    reason: Annotated[
        str | None,
        typer.Option("--reason", "-r", help="What you corrected, or why the downvotes were wrong."),
    ] = None,
    by: _By = None,
    cwd: Annotated[str | None, typer.Option("--cwd", help="Active workspace directory.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Settle all downvotes of a note, after you corrected it or found them to be wrong."""
    _, vault, _, _, votes = _ctx()
    doc, event = votes.resolve(
        vault.find(path, to_change=True),
        reason=reason,
        by=by or current_agent(),
        cwd=cwd or str(Path.cwd()),
    )
    if as_json:
        _emit_json({"path": doc.path, "votes": doc.votes.model_dump(), "event": event.model_dump()})
        return
    console.print(f"[green]Settled the downvotes of[/green] [cyan]{doc.path}[/cyan]")


@app.command("votes")
@_reports_errors
def cmd_votes(
    path: Annotated[str | None, typer.Argument(help="Optional document path filter.")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max events to display.")] = 30,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Inspect recent vote history and reasons."""
    _, vault, _, _, votes = _ctx()
    events = votes.history(_path_or_deleted(vault, path), limit=limit)

    if as_json:
        _emit_json([e.model_dump() for e in events])
        return
    if not events:
        console.print("[dim]No votes recorded yet.[/dim]")
        return
    for ev in events:
        mark = {"up": "[green]+1[/green]", "down": "[red]-1[/red]"}.get(ev.direction, "resolved")
        reason_str = f" — {ev.reason}" if ev.reason else ""
        console.print(
            f"{ev.timestamp} {mark} [cyan]{ev.path}[/cyan] [dim]({ev.by})[/dim]{reason_str}"
        )


def _lint_impl(strict: bool, prune_empty_dirs: bool, as_json: bool) -> None:
    _, vault, _, _, votes = _ctx()
    pruned: list[str] = []
    if prune_empty_dirs:
        pruned = vault.prune_empty_dirs()
    issues = VaultLinter(vault, votes).run()
    if as_json:
        _emit_json({"issues": [i.model_dump() for i in issues], "pruned_dirs": pruned})
    else:
        if pruned:
            console.print(f"[green]Pruned {len(pruned)} empty director(y/ies):[/green] {', '.join(pruned)}")
        if not issues:
            console.print("[green]Vault is healthy — no issues found.[/green]")
        else:
            for issue in issues:
                color = {"error": "red", "warning": "yellow", "info": "dim"}[issue.severity]
                loc = f" [cyan]{issue.path}[/cyan]" if issue.path else ""
                console.print(
                    f"[{color}][{issue.severity.upper()}][/{color}] "
                    f"[bold]{issue.code}[/bold]{loc}: {issue.message}"
                )
                if issue.details.get("reasons"):
                    for r in issue.details["reasons"]:
                        console.print(f"    [dim]downvote reason: {r}[/dim]")
                if issue.suggestion:
                    console.print(f"    [dim]-> {issue.suggestion}[/dim]")

    if strict and any(i.severity == "error" for i in issues):
        raise typer.Exit(1)


@app.command("lint")
@_reports_errors
def cmd_lint(
    strict: Annotated[
        bool, typer.Option("--strict", help="Exit non-zero if error-level issues exist.")
    ] = False,
    prune_empty_dirs: Annotated[
        bool, typer.Option("--prune-empty-dirs", help="Remove empty vault directories before linting.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Audit the knowledge base for broken links, downvoted notes, contradictions, and drift."""
    _lint_impl(strict=strict, prune_empty_dirs=prune_empty_dirs, as_json=as_json)


@app.command("doctor")
@_reports_errors
def cmd_doctor(
    strict: Annotated[
        bool, typer.Option("--strict", help="Exit non-zero if error-level issues exist.")
    ] = False,
    prune_empty_dirs: Annotated[
        bool, typer.Option("--prune-empty-dirs", help="Remove empty vault directories before linting.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Alias for `lint`."""
    _lint_impl(strict=strict, prune_empty_dirs=prune_empty_dirs, as_json=as_json)


@app.command("prune")
@_reports_errors
def cmd_prune(
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="List the folders without removing them.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Remove unused empty directories inside the vault."""
    _, vault, _, _, _ = _ctx()
    folders = vault.empty_dirs() if dry_run else vault.prune_empty_dirs()
    if as_json:
        _emit_json({"pruned_dirs": folders, "dry_run": dry_run})
        return
    if not folders:
        console.print("[dim]No empty directories found.[/dim]")
        return
    label = "Would remove" if dry_run else "Removed"
    console.print(f"[green]{label} {len(folders)} empty director(y/ies):[/green]")
    for folder in folders:
        console.print(f"  {folder}/")


@git_app.command("init")
@_reports_errors
def cmd_git_init(
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Initialize a local git repository inside the Kovara vault for history & rollback."""
    _, vault, _, _, _ = _ctx()
    res = vault.git.init_repo()

    if as_json:
        _emit_json(res)
        return
    console.print(f"[green]Vault git repository ready[/green] at {res['vault_dir']}")


@git_app.command("history")
@_reports_errors
def cmd_git_history(
    path: Annotated[str | None, typer.Argument(help="Optional vault-relative note path.")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max commits to show.")] = 20,
    patch: Annotated[bool, typer.Option("--patch", "-p", help="Include unified diffs.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Show git commit history for the vault or a single note."""
    _, vault, _, _, _ = _ctx()
    entries = vault.git.history(_path_or_deleted(vault, path), limit=limit, patch=patch)

    if as_json:
        _emit_json(entries)
        return
    if not entries:
        console.print("[dim]No commits found.[/dim]")
        return
    for entry in entries:
        console.print(f"[cyan]{entry['short_sha']}[/cyan] {entry['date'][:19]}  {entry['subject']}")
        if patch and entry.get("patch"):
            typer.echo(entry["patch"])


@git_app.command("restore")
@_reports_errors
def cmd_git_restore(
    rev: Annotated[str, typer.Argument(help="Git revision (SHA, HEAD~1, etc.).")],
    path: Annotated[str | None, typer.Argument(help="Optional note path (omit for whole vault).")] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Show the changes as a diff without applying them.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Restore a note (or the vault) from a git revision and immediately resync the index."""
    _, vault, index, _, _ = _ctx()
    path = _path_or_deleted(vault, path)
    if dry_run:
        diff = vault.git.preview_restore(rev, path)
        if as_json:
            _emit_json({"revision": rev, "path": path or ".", "dry_run": True, "diff": diff})
        else:
            typer.echo(diff or "Nothing would change.", nl=not diff)
        return
    res = vault.git.restore(rev, path)

    sync_stats = index.sync(force=False)
    if as_json:
        _emit_json({**res, "sync": sync_stats})
        return
    console.print(f"[green]Restored[/green] {res['path']} from [cyan]{res['revision']}[/cyan]")


@git_app.command("status")
@_reports_errors
def cmd_git_status(
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """List vault files that differ from the last commit."""
    _, vault, _, _, _ = _ctx()
    changes = vault.git.status()
    if as_json:
        _emit_json({"changes": changes, "auto_commit": vault.config.git.auto_commit})
        return
    if not changes:
        console.print("[green]Everything is committed.[/green]")
    for change in changes:
        console.print(f"{change['state']:<9} [cyan]{escape(change['path'])}[/cyan]")


@git_app.command("diff")
@_reports_errors
def cmd_git_diff(
    path: Annotated[str | None, typer.Argument(help="Optional note path or file name.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Show changes since the last commit (new files are listed by `git status`)."""
    _, vault, _, _, _ = _ctx()
    path = _path_or_deleted(vault, path)
    diff = vault.git.diff(path)
    if as_json:
        _emit_json({"path": path or ".", "diff": diff})
        return
    typer.echo(diff or "No changes.", nl=not diff)


@git_app.command("commit")
@_reports_errors
def cmd_git_commit(
    paths: Annotated[
        list[str] | None, typer.Argument(help="Notes to commit (default: all changes).")
    ] = None,
    message: Annotated[
        str, typer.Option("--message", "-m", help="Commit message.")
    ] = "kovara: save changes",
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Commit vault changes, for vaults without git.auto_commit or after manual edits."""
    _, vault, _, _, _ = _ctx()
    committed = vault.git.commit(message, [_path_or_deleted(vault, p) for p in paths or []])
    if as_json:
        _emit_json({"committed": committed, "message": message})
        return
    if committed:
        console.print(f"[green]Committed[/green] {len(committed)} file(s).")
    else:
        console.print("[dim]Nothing to commit.[/dim]")


def _is_interactive() -> bool:
    """Whether a person answers, as far as that can be told."""
    return sys.stdin.isatty() and sys.stdout.isatty() and current_agent() == UNKNOWN_AGENT


def _team_folder() -> tuple[TeamNotes, WorkspaceIdentity, Path]:
    team, workspace = TeamNotes(KovaraConfig.load()), detect_workspace()
    folder = team.folder(workspace)
    if folder is None:
        raise ValueError(f"No .kovara/ folder in the repository of {workspace.cwd}")
    return team, workspace, folder


@team_app.command("trust")
@_reports_errors
def cmd_team_trust() -> None:
    """Agree to use the notes in this repository's .kovara/ folder, now and after each pull."""
    team, workspace, folder = _team_folder()
    if not _is_interactive():
        raise ValueError(
            "Only the user can decide this, because the notes reach all of their agents: "
            "run `kovara-cli team trust` yourself in a terminal."
        )
    notes = Vault(team.config_for(workspace)).list_docs()
    console.print(f"[bold]{len(notes)} note(s) in {folder}[/bold]")
    for note in notes[:20]:
        console.print(f"  [cyan]{note.path}[/cyan] {escape(note.title)}", soft_wrap=True)
    console.print(
        f"Agents will use them as information in {workspace.repo or workspace.git_root}. Anyone who "
        "can commit there can change them, so agree only if you trust these people.",
        soft_wrap=True,
    )
    typer.confirm("Use these notes?", abort=True)
    team.trust(workspace)
    console.print("[green]Agreed.[/green] Undo it with `kovara-cli team untrust`.")


@team_app.command("untrust")
@_reports_errors
def cmd_team_untrust() -> None:
    """Stop using the notes in this repository's .kovara/ folder."""
    team = TeamNotes(KovaraConfig.load())
    team.untrust(detect_workspace())
    console.print("[green]The team notes of this repository are no longer used.[/green]")


@team_app.command("status")
@_reports_errors
def cmd_team_status(
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Show whether this repository has team notes and whether they are used."""
    team, workspace, folder = _team_folder()
    status = {
        "folder": str(folder),
        "notes": len(Vault(team.config_for(workspace)).iter_doc_paths()),
        "trusted": team.is_trusted(workspace),
    }
    if as_json:
        _emit_json(status)
        return
    used = "used" if status["trusted"] else "not used, see `kovara-cli team trust`"
    console.print(f"{status['notes']} note(s) in {folder}: {used}", soft_wrap=True)


@app.command("reindex")
@_reports_errors
def cmd_reindex(
    force: Annotated[bool, typer.Option("--force", help="Rebuild index from scratch.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Sync or rebuild the local SQLite FTS5 + embedding index from Markdown files."""
    _, _, index, _, _ = _ctx()
    stats = index.sync(force=force, embed_seconds=None)
    if as_json:
        _emit_json(stats)
        return
    console.print(
        f"[green]Index synced:[/green] {stats['total']} total, "
        f"{stats['indexed']} indexed, {stats['removed']} removed, {stats['embedded']} embedded."
    )


@app.command("info")
@_reports_errors
def cmd_info(
    cwd: Annotated[str | None, typer.Option("--cwd", help="Workspace directory to inspect.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Show Kovara vault location, counts, embedding config, and active workspace identity."""
    cfg, vault, _, _, _ = _ctx()
    ws = detect_workspace(cwd or Path.cwd())
    docs = vault.iter_doc_paths()
    info = {
        "home": str(cfg.home),
        "vault_dir": str(cfg.vault_dir),
        "db_path": str(cfg.db_path),
        "doc_count": len(docs),
        "git_enabled": vault.git.is_repo,
        "git_auto_commit": cfg.git.auto_commit,
        "embeddings": {
            "provider": cfg.embeddings.provider,
            "model": cfg.embeddings.model,
        },
        "reranker": {"provider": cfg.reranker.provider, "model": cfg.reranker.model},
        "workspace": ws.model_dump(),
    }
    if as_json:
        _emit_json(info)
        return
    console.print(f"[bold]Home:[/bold]      {info['home']}")
    console.print(f"[bold]Vault:[/bold]     {info['vault_dir']} ({info['doc_count']} docs)")
    console.print(
        f"[bold]Search:[/bold]    SQLite FTS5 + embeddings={cfg.embeddings.provider}"
        + (f" ({cfg.embeddings.model})" if cfg.embeddings.provider != "none" else "")
        + (f" + reranker={cfg.reranker.model}" if cfg.reranker.provider != "none" else "")
    )
    console.print(
        f"[bold]Git:[/bold]       {'repo initialized' if info['git_enabled'] else 'off'}"
        + (" (auto-commit)" if info["git_auto_commit"] else "")
    )
    console.print(f"[bold]Workspace:[/bold] {ws.repo or ws.project_name or ws.cwd}")
    if ws.root_commit:
        console.print(f"[bold]Root SHA:[/bold]  {ws.root_commit}")
    if ws.stack_hints:
        console.print(f"[bold]Stack:[/bold]     {', '.join(ws.stack_hints)}")


@app.command("prime")
def cmd_prime(
    cwd: Annotated[
        str | None, typer.Option("--cwd", help="Workspace directory (defaults to current).")
    ] = None,
    max_tokens: Annotated[
        int, typer.Option("--max-tokens", min=100, help="Approximate size limit.")
    ] = 500,
) -> None:
    """Print a short brief of pinned and repository notes for the start of a session."""
    _, _, index, _, _ = _ctx()
    brief = build_brief(index, detect_workspace(cwd or Path.cwd()), max_tokens=max_tokens)
    if brief:
        typer.echo(brief)


@app.command("hook")
def cmd_hook(
    event: Annotated[str, typer.Argument(help="SessionStart, PreCompact or Stop.")],
    harness: Annotated[
        str, typer.Option("--harness", help=f"One of: {', '.join(HARNESSES)}.")
    ] = "auto",
) -> None:
    """Answer an agent lifecycle hook (JSON on stdin and stdout; always exits 0)."""
    if output := run_hook(event, read_stdin(), harness=harness):
        typer.echo(output)


@app.command("setup")
@_reports_errors
def cmd_setup(
    harness: Annotated[
        list[str] | None,
        typer.Option(
            "--harness",
            "-H",
            help="Target harness: claude-code, codex, opencode, antigravity, cursor, copilot, "
            "claude-desktop (MCP server only), or all.",
        ),
    ] = None,
    copy: Annotated[
        bool | None,
        typer.Option(
            "--copy/--symlink",
            help="Copy or symlink skill folders (defaults to copy if installed via wheel).",
        ),
    ] = None,
    with_hooks: Annotated[
        bool,
        typer.Option(
            "--with-hooks",
            help="Also show relevant notes at session start. Not needed if the Kovara plugin is "
            "installed (Antigravity and OpenCode always need it).",
        ),
    ] = False,
    stop_hook: Annotated[
        bool,
        typer.Option(
            "--stop-hook",
            help="With hooks, also ask once per session to rate used notes and save lessons.",
        ),
    ] = False,
    status: Annotated[
        bool, typer.Option("--status", help="Only show what is installed.")
    ] = False,
    verify: Annotated[
        bool, typer.Option("--verify", help="Only check that the MCP server starts and answers.")
    ] = False,
    uninstall: Annotated[
        bool, typer.Option("--uninstall", help="Remove the skills and hooks that setup installed.")
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Preview changes without modifying disk.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Install Kovara skills and print MCP server config for agent harnesses."""
    selected = harness or ["all"]
    if status + uninstall + verify > 1:
        err_console.print("[red]Error:[/red] Pass only one of --status, --verify and --uninstall.")
        raise typer.Exit(1)
    if verify:
        _verify_setup(as_json=as_json)
        return
    if status:
        report = setup_status()
    elif uninstall:
        report = uninstall_from_harnesses(selected, dry_run=dry_run)
    else:
        report = install_skills_for_harnesses(
            selected, copy=copy, with_hooks=with_hooks, stop_hook=stop_hook, dry_run=dry_run
        )

    if as_json:
        _emit_json(report)
        return
    if status:
        _print_setup_status(report)
    elif uninstall:
        for item in report["harnesses"]:
            console.print(
                f"[bold]{item['harness']}[/bold]: skills {item['skills']}, "
                f"hooks {item['hooks']['action']}"
            )
    else:
        _print_setup(report)
    for name, path in report.get("commands", {}).items():
        if path is None:
            err_console.print(
                f"[yellow]Warning:[/yellow] {name} is not on your PATH, so agents cannot start it. "
                "Install Kovara with `uv tool install .`, then run `uv tool update-shell`."
            )


def _verify_setup(*, as_json: bool) -> None:
    from kovara.setup_check import verify_server

    report = verify_server()
    if as_json:
        _emit_json(report)
    elif not report["works"]:
        err_console.print(f"[red]The MCP server does not work:[/red] {escape(report['error'])}")
    else:
        console.print(
            f"[green]The MCP server works[/green] (version {report['version']}, "
            f"{report['milliseconds']} ms, tools: {', '.join(report['tools'])})"
        )
        if not report["found_by_apps"]:
            console.print(
                "Apps opened from the Dock or Finder do not find it by its name. If one reports "
                "that kovara-mcp is missing, use the full path as `command` in its MCP settings:"
            )
            console.print(f"  {report['command']}", markup=False, soft_wrap=True)
    if not report["works"]:
        raise typer.Exit(1)


def _print_setup_status(report: dict) -> None:
    for item in report["harnesses"]:
        console.print(
            f"[bold]{item['harness']}[/bold]: skills {item['skills']} "
            f"[dim]({item['skills_dir']})[/dim], hooks {item['hooks']}"
        )
        for old in item["old_copies"]:
            console.print(f"  [yellow]old copy, run setup to remove:[/yellow] {old}")
    console.print("[dim]Skills and hooks from an installed Kovara plugin are not listed.[/dim]")


def _print_setup(report: dict) -> None:
    for item in report["harnesses"]:
        console.print(f"\n[bold]{item['harness']}[/bold] ({item['skills_dir']})")
        for skill in item["skills"]:
            console.print(f"  ({skill['action']}) {skill['skill']} -> {skill['destination']}")
        for old in item["removed_old_copies"]:
            console.print(f"  (removed old copy) {old}")
        if hooks := item.get("hooks"):
            detail = hooks.get("path") or f"[red]{hooks['error']}[/red]"
            console.print(f"  ({hooks['action']}) hooks -> {detail}")
        if item["install_commands"]:
            console.print("  [dim]Install the plugin (skills, hooks and MCP server):[/dim]")
            for command in item["install_commands"]:
                console.print(f"    {command}", soft_wrap=True)
        _print_snippet(item)
    for item in report["mcp_only"]:
        console.print(f"\n[bold]{item['harness']}[/bold]")
        _print_snippet(item)


def _print_snippet(item: dict) -> None:
    console.print(f"  [dim]{item['mcp_note']}[/dim]")
    for line in item["mcp_snippet"].splitlines():
        console.print(f"    {line}", markup=False, soft_wrap=True)


@app.command("web")
def cmd_web(
    host: Annotated[str, typer.Option("--host", help="Bind address.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", "-p", help="Port number.")] = 7337,
    open_browser: Annotated[
        bool, typer.Option("--open", help="Open the Web UI in your default browser.")
    ] = False,
    dev: Annotated[
        bool,
        typer.Option("--dev", help="Trust the Vite dev server on port 5173 (UI development only)."),
    ] = False,
) -> None:
    """Launch the local Kovara Web UI."""
    import secrets

    import uvicorn

    from kovara.web.security import is_loopback
    from kovara.web.server import create_app

    token = os.environ.get("KOVARA_WEB_TOKEN") or secrets.token_urlsafe(32)
    url = f"http://{f'[{host}]' if ':' in host else host}:{port}/"
    if not is_loopback(host):
        url += f"?token={token}"
        err_console.print(
            "[yellow]Warning:[/yellow] listening beyond this machine over plain HTTP. "
            "Anyone with the token below can edit your notes."
        )
    console.print(f"[bold]Kovara Web UI[/bold] running at [cyan]{url}[/cyan]", soft_wrap=True)
    if open_browser:
        webbrowser.open(url)
    uvicorn.run(
        create_app(host=host, port=port, token=token, dev=dev),
        host=host,
        port=port,
        log_level="warning",
        timeout_graceful_shutdown=1,  # open pages listen for changes and would delay Ctrl+C
    )


@app.command(
    "mcp", context_settings={"allow_extra_args": True, "ignore_unknown_options": True}
)
def cmd_mcp(ctx: typer.Context) -> None:
    """Run the Kovara MCP server; takes the same options as `kovara-mcp`, see `kovara-mcp --help`."""
    from kovara.mcp_server import main as run_mcp

    run_mcp(ctx.args)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
