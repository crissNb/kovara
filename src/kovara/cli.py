"""Command-line interface for Kovara (`kovara-cli` / `kovara`)."""

from __future__ import annotations

import json
import sys
import webbrowser
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table
from rich.tree import Tree

from kovara.config import KovaraConfig
from kovara.graph import KnowledgeGraph
from kovara.index import SearchIndex
from kovara.lint import VaultLinter
from kovara.markdown import normalize_doc_path, utc_now_iso
from kovara.models import Relation, RelationType, Scope, TreeNode, VoteDirection
from kovara.setup_harness import install_skills_for_harnesses
from kovara.vault import DocExistsError, DocNotFoundError, Vault
from kovara.voting import VoteStore
from kovara.workspace import build_origin_from_workspace, detect_workspace

app = typer.Typer(
    name="kovara-cli",
    help="Shared Markdown knowledge base CLI for AI coding agents across harnesses.",
    no_args_is_help=True,
)
console = Console()
err_console = Console(stderr=True)

_VALID_REL_TYPES = {"related", "depends_on", "supersedes", "contradicts", "part_of"}


def _ctx() -> tuple[KovaraConfig, Vault, SearchIndex, KnowledgeGraph, VoteStore]:
    cfg = KovaraConfig.load()
    vault = Vault(cfg)
    index = SearchIndex(vault, cfg)
    graph = KnowledgeGraph(vault)
    votes = VoteStore(vault, index)
    return cfg, vault, index, graph, votes


def _emit_json(data: object) -> None:
    typer.echo(json.dumps(data, indent=2, ensure_ascii=False))


def _parse_rel_spec(spec: str) -> Relation:
    """Parse ``target`` or ``type:target`` or ``type:target:note``."""
    parts = spec.split(":", 2)
    if len(parts) >= 2 and parts[0].strip().lower() in _VALID_REL_TYPES:
        rel_type: RelationType = parts[0].strip().lower()  # type: ignore[assignment]
        target = normalize_doc_path(parts[1].strip())
        note = parts[2].strip() if len(parts) == 3 and parts[2].strip() else None
        return Relation(target=target, type=rel_type, note=note, source="frontmatter")
    return Relation(target=normalize_doc_path(spec.strip()), type="related", source="frontmatter")


def _vote_badge(up: int, down: int) -> str:
    if up == 0 and down == 0:
        return "0"
    return f"+{up}/-{down}"


@app.command("search")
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
    directory: Annotated[
        str, typer.Option("--dir", help="Filter results to a vault directory prefix.")
    ] = "",
    tag: Annotated[str | None, typer.Option("--tag", help="Filter results by tag.")] = None,
    scope: Annotated[
        Scope | None, typer.Option("--scope", help="Filter to 'global' or 'project'.")
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Maximum results.")] = 10,
    mode: Annotated[
        str, typer.Option("--mode", help="Search mode: auto, fts, or hybrid.")
    ] = "auto",
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Search the knowledge base with BM25, optional embeddings, workspace scoping, and votes."""
    _, _, index, _, _ = _ctx()
    active_cwd = cwd if cwd is not None else str(Path.cwd())
    hits = index.search(
        query,
        cwd=active_cwd,
        limit=limit,
        include_all_projects=all_projects,
        directory=directory,
        tag=tag,
        scope_filter=scope,
        mode=mode,
    )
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
        table.add_row(
            f"{hit.score:.2f}",
            hit.path,
            hit.title,
            hit.scope,
            votes_str,
            str(hit.relation_count),
        )
    console.print(table)


@app.command("read")
def cmd_read(
    path: Annotated[str, typer.Argument(help="Vault-relative knowledge path.")],
    raw: Annotated[bool, typer.Option("--raw", help="Print raw Markdown file unchanged.")] = False,
    meta: Annotated[
        bool, typer.Option("--meta", help="Include metadata, adjacent, and relations summary.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Read a knowledge document."""
    _, vault, _, graph, _ = _ctx()
    try:
        doc = vault.read(path)
    except (DocNotFoundError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

    if as_json:
        payload = doc.model_dump()
        if meta:
            payload["adjacent"] = vault.adjacent(doc.path).model_dump()
            payload["relations_resolved"] = graph.relations_for(doc.path, depth=1).model_dump()
        _emit_json(payload)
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
            f"path: {doc.path} | scope: {doc.scope} | "
            f"votes: {_vote_badge(doc.votes.up, doc.votes.down)} | "
            f"siblings: {len(adj.same_dir)} | "
            f"relations: {len(rels.outgoing)} out / {len(rels.incoming)} in"
        )


@app.command("ls")
def cmd_ls(
    directory: Annotated[str, typer.Argument(help="Vault directory to list.")] = "",
    recursive: Annotated[bool, typer.Option("--recursive", "-r", help="List recursively.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """List directories and knowledge documents in the vault."""
    _, vault, _, _, _ = _ctx()
    try:
        listing = vault.ls(directory, recursive=recursive)
    except ValueError as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

    if as_json:
        _emit_json(listing)
        return

    if not listing["directories"] and not listing["docs"]:
        console.print("[dim]Empty directory.[/dim]")
        return

    for d in listing["directories"]:
        if isinstance(d, dict):
            console.print(f"[bold blue]{d['path']}/[/bold blue] [dim]({d['doc_count']})[/dim]")
        else:
            console.print(f"[bold blue]{d}/[/bold blue]")
    for doc in listing["docs"]:
        v = doc["votes"]
        flag = " [red][needs-review][/red]" if doc["needs_review"] else ""
        console.print(
            f"  [cyan]{doc['path']}[/cyan]  {doc['title']} "
            f"[dim]({doc['scope']}, {_vote_badge(v['up'], v['down'])})[/dim]{flag}"
        )


@app.command("tree")
def cmd_tree(
    directory: Annotated[str, typer.Argument(help="Root vault directory.")] = "",
    depth: Annotated[int | None, typer.Option("--depth", "-d", help="Maximum tree depth.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Display the organic directory hierarchy of the knowledge base."""
    _, vault, _, _, _ = _ctx()
    try:
        root = vault.tree(directory, max_depth=depth)
    except ValueError as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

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
def cmd_adjacent(
    path: Annotated[str, typer.Argument(help="Target knowledge document path.")],
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Find knowledge documents hierarchically adjacent to a note (same, parent, child dirs)."""
    _, vault, _, _, _ = _ctx()
    try:
        adj = vault.adjacent(path)
    except (DocNotFoundError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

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
def cmd_relations(
    path: Annotated[str, typer.Argument(help="Target knowledge document path.")],
    depth: Annotated[int, typer.Option("--depth", "-d", help="Graph hop depth (1-4).")] = 1,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Inspect outgoing relations, incoming backlinks, and multi-hop graph connections."""
    _, _, _, graph, _ = _ctx()
    try:
        rels = graph.relations_for(path, depth=max(1, min(depth, 4)))
    except (DocNotFoundError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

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
            lines.append(f'  "{node.id}" [label="{label}", shape={shape}];')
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
    tags: list[str] | None,
    rels: list[str] | None,
    applies_to: list[str] | None,
    content: str | None,
    file_path: Path | None,
    cwd: str | None,
    no_origin: bool,
    overwrite: bool,
    as_json: bool,
) -> None:
    _, vault, index, _, _ = _ctx()

    body = ""
    if file_path is not None:
        if str(file_path) == "-":
            body = sys.stdin.read()
        else:
            body = file_path.read_text(encoding="utf-8")
    elif content is not None:
        body = content
    elif not sys.stdin.isatty():
        body = sys.stdin.read()

    norm_path = normalize_doc_path(path)
    resolved_title = (title or "").strip()
    if not resolved_title:
        for line in body.splitlines():
            if line.startswith("# "):
                resolved_title = line[2:].strip()
                break
    if not resolved_title:
        stem = norm_path.rsplit("/", 1)[-1].removesuffix(".md")
        resolved_title = stem.replace("-", " ").replace("_", " ").title()

    origin = None
    if not no_origin:
        ws = detect_workspace(cwd or Path.cwd())
        origin = build_origin_from_workspace(ws, captured_at=utc_now_iso())

    parsed_rels = [_parse_rel_spec(r) for r in (rels or [])]
    resolved_applies = list(applies_to or [])
    if scope == "project" and not resolved_applies and origin and origin.repo:
        resolved_applies = [origin.repo]

    try:
        doc = vault.create(
            norm_path,
            title=resolved_title,
            body=body,
            summary=summary,
            scope=scope,
            tags=tags or [],
            origin=origin,
            applies_to=resolved_applies,
            relations=parsed_rels,
            overwrite=overwrite,
        )
    except (DocExistsError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

    index.sync(force=False)
    if as_json:
        _emit_json(doc.model_dump())
        return
    console.print(f"[green]Stored[/green] [cyan]{doc.path}[/cyan] ({doc.scope})")


@app.command("add")
def cmd_add(
    path: Annotated[str, typer.Argument(help="Vault-relative path (dirs created automatically).")],
    title: Annotated[str | None, typer.Option("--title", "-t", help="Document title.")] = None,
    summary: Annotated[str, typer.Option("--summary", "-s", help="One-sentence summary.")] = "",
    scope: Annotated[
        Scope, typer.Option("--scope", help="Visibility scope: 'global' or 'project'.")
    ] = "global",
    tag: Annotated[list[str] | None, typer.Option("--tag", help="Tag (repeatable).")] = None,
    rel: Annotated[
        list[str] | None,
        typer.Option("--rel", help="Relation: 'target' or 'type:target[:note]' (repeatable)."),
    ] = None,
    applies_to: Annotated[
        list[str] | None,
        typer.Option("--applies-to", help="Repo slug for project scope (repeatable)."),
    ] = None,
    content: Annotated[
        str | None, typer.Option("--content", "-c", help="Markdown body text.")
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
    overwrite: Annotated[
        bool, typer.Option("--overwrite", help="Overwrite if document already exists.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Ingest a new knowledge document into the vault (directories created organically)."""
    _ingest_impl(
        path=path,
        title=title,
        summary=summary,
        scope=scope,
        tags=tag,
        rels=rel,
        applies_to=applies_to,
        content=content,
        file_path=file,
        cwd=cwd,
        no_origin=no_origin,
        overwrite=overwrite,
        as_json=as_json,
    )


@app.command("ingest")
def cmd_ingest(
    path: Annotated[str, typer.Argument(help="Vault-relative path (dirs created automatically).")],
    title: Annotated[str | None, typer.Option("--title", "-t", help="Document title.")] = None,
    summary: Annotated[str, typer.Option("--summary", "-s", help="One-sentence summary.")] = "",
    scope: Annotated[
        Scope, typer.Option("--scope", help="Visibility scope: 'global' or 'project'.")
    ] = "global",
    tag: Annotated[list[str] | None, typer.Option("--tag", help="Tag (repeatable).")] = None,
    rel: Annotated[
        list[str] | None,
        typer.Option("--rel", help="Relation: 'target' or 'type:target[:note]' (repeatable)."),
    ] = None,
    applies_to: Annotated[
        list[str] | None,
        typer.Option("--applies-to", help="Repo slug for project scope (repeatable)."),
    ] = None,
    content: Annotated[
        str | None, typer.Option("--content", "-c", help="Markdown body text.")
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
    overwrite: Annotated[
        bool, typer.Option("--overwrite", help="Overwrite if document already exists.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Alias for `add` — ingest a knowledge document with auto-detected provenance."""
    _ingest_impl(
        path=path,
        title=title,
        summary=summary,
        scope=scope,
        tags=tag,
        rels=rel,
        applies_to=applies_to,
        content=content,
        file_path=file,
        cwd=cwd,
        no_origin=no_origin,
        overwrite=overwrite,
        as_json=as_json,
    )


@app.command("update")
def cmd_update(
    path: Annotated[str, typer.Argument(help="Existing knowledge document path.")],
    title: Annotated[str | None, typer.Option("--title", "-t", help="Updated title.")] = None,
    summary: Annotated[str | None, typer.Option("--summary", "-s", help="Updated summary.")] = None,
    scope: Annotated[Scope | None, typer.Option("--scope", help="Updated scope.")] = None,
    tag: Annotated[
        list[str] | None, typer.Option("--tag", help="Replace tags (repeatable).")
    ] = None,
    applies_to: Annotated[
        list[str] | None, typer.Option("--applies-to", help="Replace applies_to (repeatable).")
    ] = None,
    content: Annotated[
        str | None, typer.Option("--content", "-c", help="Replace Markdown body.")
    ] = None,
    append: Annotated[
        str | None, typer.Option("--append", help="Append text to existing Markdown body.")
    ] = None,
    file: Annotated[
        Path | None, typer.Option("--file", "-f", help="Replace body from file or '-' for stdin.")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Update metadata or body of an existing knowledge document."""
    _, vault, index, _, _ = _ctx()
    try:
        existing = vault.read(path)
    except (DocNotFoundError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

    new_body: str | None = None
    if file is not None:
        new_body = sys.stdin.read() if str(file) == "-" else file.read_text(encoding="utf-8")
    elif content is not None:
        new_body = content
    elif append is not None:
        base = existing.body.rstrip("\n")
        new_body = f"{base}\n\n{append}\n" if base else f"{append}\n"

    updated = vault.update(
        path,
        title=title,
        summary=summary,
        body=new_body,
        scope=scope,
        tags=tag,
        applies_to=applies_to,
    )
    index.sync(force=False)
    if as_json:
        _emit_json(updated.model_dump())
        return
    console.print(f"[green]Updated[/green] [cyan]{updated.path}[/cyan]")


@app.command("mv")
def cmd_mv(
    src: Annotated[str, typer.Argument(help="Current document path.")],
    dst: Annotated[str, typer.Argument(help="New document path.")],
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Move or rename a document and rewrite all incoming links across the vault."""
    _, vault, index, _, _ = _ctx()
    try:
        moved, rewritten = vault.move(src, dst)
    except (DocNotFoundError, DocExistsError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

    index.sync(force=False)
    if as_json:
        _emit_json({"moved_to": moved.path, "rewritten_backlinks": rewritten})
        return
    console.print(
        f"[green]Moved[/green] to [cyan]{moved.path}[/cyan] "
        f"[dim](updated {len(rewritten)} backlink file(s))[/dim]"
    )


@app.command("rm")
def cmd_rm(
    path: Annotated[str, typer.Argument(help="Document path to delete.")],
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Delete a knowledge document and prune empty parent directories."""
    _, vault, index, _, _ = _ctx()
    try:
        deleted = vault.delete(path)
    except (DocNotFoundError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

    index.sync(force=False)
    if as_json:
        _emit_json({"deleted": deleted})
        return
    console.print(f"[yellow]Deleted[/yellow] [cyan]{deleted}[/cyan]")


@app.command("link")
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
    try:
        doc = vault.add_relation(src, target, rel_type=rel_type, note=note)
    except (DocNotFoundError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

    index.sync(force=False)
    if as_json:
        _emit_json(doc.model_dump())
        return
    console.print(
        f"[green]Linked[/green] [cyan]{doc.path}[/cyan] --[{rel_type}]--> "
        f"[cyan]{normalize_doc_path(target)}[/cyan]"
    )


@app.command("unlink")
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
    try:
        doc = vault.remove_relation(src, target, rel_type=rel_type)
    except (DocNotFoundError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

    index.sync(force=False)
    if as_json:
        _emit_json(doc.model_dump())
        return
    console.print(
        f"[yellow]Unlinked[/yellow] [cyan]{doc.path}[/cyan] -/-> "
        f"[cyan]{normalize_doc_path(target)}[/cyan]"
    )


@app.command("vote")
def cmd_vote(
    direction: Annotated[VoteDirection, typer.Argument(help="Vote direction: 'up' or 'down'.")],
    path: Annotated[str, typer.Argument(help="Knowledge document path.")],
    reason: Annotated[
        str | None,
        typer.Option("--reason", "-r", help="Short reason (strongly recommended for downvotes)."),
    ] = None,
    by: Annotated[
        str, typer.Option("--by", help="Voter harness or identity (e.g. claude-code, codex, human).")
    ] = "agent",
    cwd: Annotated[str | None, typer.Option("--cwd", help="Active workspace directory.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Vote a knowledge document up (valid/useful) or down (wrong/stale/harmful)."""
    _, _, _, _, votes = _ctx()
    try:
        doc, event = votes.vote(
            path,
            direction,
            reason=reason,
            by=by,
            cwd=cwd or str(Path.cwd()),
        )
    except (DocNotFoundError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

    if as_json:
        _emit_json({"path": doc.path, "votes": doc.votes.model_dump(), "event": event.model_dump()})
        return
    color = "green" if direction == "up" else "red"
    console.print(
        f"[{color}]Voted {direction}[/{color}] [cyan]{doc.path}[/cyan] "
        f"-> {_vote_badge(doc.votes.up, doc.votes.down)}"
    )


@app.command("votes")
def cmd_votes(
    path: Annotated[str | None, typer.Argument(help="Optional document path filter.")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max events to display.")] = 30,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Inspect recent vote history and reasons."""
    _, _, _, _, votes = _ctx()
    events = votes.history(path, limit=limit)
    if as_json:
        _emit_json([e.model_dump() for e in events])
        return
    if not events:
        console.print("[dim]No votes recorded yet.[/dim]")
        return
    for ev in events:
        mark = "[green]+1[/green]" if ev.direction == "up" else "[red]-1[/red]"
        reason_str = f" — {ev.reason}" if ev.reason else ""
        console.print(
            f"{ev.timestamp} {mark} [cyan]{ev.path}[/cyan] [dim]({ev.by})[/dim]{reason_str}"
        )


def _lint_impl(strict: bool, as_json: bool) -> None:
    _, vault, _, _, votes = _ctx()
    issues = VaultLinter(vault, votes).run()
    if as_json:
        _emit_json([i.model_dump() for i in issues])
    elif not issues:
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
def cmd_lint(
    strict: Annotated[
        bool, typer.Option("--strict", help="Exit non-zero if error-level issues exist.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Audit the knowledge base for broken links, downvoted notes, contradictions, and drift."""
    _lint_impl(strict=strict, as_json=as_json)


@app.command("doctor")
def cmd_doctor(
    strict: Annotated[
        bool, typer.Option("--strict", help="Exit non-zero if error-level issues exist.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Alias for `lint`."""
    _lint_impl(strict=strict, as_json=as_json)


@app.command("reindex")
def cmd_reindex(
    force: Annotated[bool, typer.Option("--force", help="Rebuild index from scratch.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Sync or rebuild the local SQLite FTS5 + embedding index from Markdown files."""
    _, _, index, _, _ = _ctx()
    stats = index.sync(force=force)
    if as_json:
        _emit_json(stats)
        return
    console.print(
        f"[green]Index synced:[/green] {stats['total']} total, "
        f"{stats['indexed']} indexed, {stats['removed']} removed, {stats['embedded']} embedded."
    )


@app.command("info")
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
        "embeddings": {
            "provider": cfg.embeddings.provider,
            "model": cfg.embeddings.model,
        },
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
    )
    console.print(f"[bold]Workspace:[/bold] {ws.repo or ws.project_name or ws.cwd}")
    if ws.root_commit:
        console.print(f"[bold]Root SHA:[/bold]  {ws.root_commit}")
    if ws.stack_hints:
        console.print(f"[bold]Stack:[/bold]     {', '.join(ws.stack_hints)}")


@app.command("setup")
def cmd_setup(
    harness: Annotated[
        list[str] | None,
        typer.Option(
            "--harness",
            "-H",
            help="Target harness: claude-code, codex, opencode, antigravity, or all.",
        ),
    ] = None,
    copy: Annotated[
        bool, typer.Option("--copy", help="Copy skill folders instead of symlinking.")
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Preview changes without modifying disk.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> None:
    """Install Kovara skills and print MCP server config for agent harnesses."""
    selected = harness or ["all"]
    try:
        report = install_skills_for_harnesses(selected, copy=copy, dry_run=dry_run)
    except (FileNotFoundError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

    if as_json:
        _emit_json(report)
        return

    for item in report["harnesses"]:
        console.print(f"\n[bold]{item['harness']}[/bold] ({item['skills_dir']})")
        for sk in item["skills"]:
            console.print(f"  [{sk['action']}] {sk['skill']} -> {sk['destination']}")
        console.print(f"  [dim]{item['mcp_note']}[/dim]")
        for line in item["mcp_snippet"].splitlines():
            console.print(f"    {line}")


@app.command("web")
def cmd_web(
    host: Annotated[str, typer.Option("--host", help="Bind address.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", "-p", help="Port number.")] = 7337,
    open_browser: Annotated[
        bool, typer.Option("--open", help="Open the Web UI in your default browser.")
    ] = False,
) -> None:
    """Launch the local Kovara Web UI."""
    import uvicorn

    from kovara.web.server import create_app

    url = f"http://{host}:{port}"
    console.print(f"[bold]Kovara Web UI[/bold] running at [cyan]{url}[/cyan]")
    if open_browser:
        webbrowser.open(url)
    uvicorn.run(create_app(), host=host, port=port, log_level="warning")


@app.command("mcp")
def cmd_mcp() -> None:
    """Run the Kovara MCP stdio server (same as `kovara-mcp`)."""
    from kovara.mcp_server import main as run_mcp

    run_mcp()


def main() -> None:
    app()


if __name__ == "__main__":
    main()
