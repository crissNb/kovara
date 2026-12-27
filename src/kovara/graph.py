"""Links between notes and the folder hierarchy, as lists and as a graph."""

from __future__ import annotations

import posixpath
from collections import defaultdict

from kovara.index import SearchIndex
from kovara.links import NoteNames
from kovara.markdown import normalize_dir_path, normalize_doc_path
from kovara.models import (
    GraphData,
    GraphEdge,
    GraphNode,
    KnowledgeDoc,
    RelationEdgeInfo,
    RelationsResult,
    Scope,
)


def links_between(
    docs: list[KnowledgeDoc],
) -> tuple[
    dict[str, list[RelationEdgeInfo]],
    dict[str, list[RelationEdgeInfo]],
    list[tuple[str, str, list[str]]],
]:
    """Outgoing and incoming links per note, and short links that fit several notes.

    For lint, which reads the notes from disk anyway; everything else uses the index.
    """
    known = {d.path: d for d in docs}
    names = NoteNames(known)
    outgoing: dict[str, list[RelationEdgeInfo]] = {}
    incoming: dict[str, list[RelationEdgeInfo]] = defaultdict(list)
    ambiguous: list[tuple[str, str, list[str]]] = []

    for doc in docs:
        for raw_target in (*(r.target for r in doc.relations), *doc.inline_links):
            if candidates := names.ambiguous(raw_target):
                ambiguous.append((doc.path, raw_target, candidates))

        written = [(names.resolve(r.target), r.type, r.note) for r in doc.relations]
        related = {doc.path, *(target for target, _, _ in written)}
        inline = (names.resolve(target) for target in doc.inline_links)
        written += [(target, "wikilink", None) for target in inline if target not in related]
        edges: dict[tuple[str, str], RelationEdgeInfo] = {}
        for target, kind, note in written:
            edge = RelationEdgeInfo(
                source=doc.path,
                target=target,
                type=kind,
                note=note,
                origin_kind="inline" if kind == "wikilink" else "frontmatter",
                exists=target in known,
                target_title=known[target].title if target in known else None,
                source_title=doc.title,
            )
            edges.setdefault((target, kind), edge)
        outgoing[doc.path] = list(edges.values())
        for edge in edges.values():
            incoming[edge.target].append(edge)
    return outgoing, incoming, ambiguous


class KnowledgeGraph:
    """Backlinks, links across several hops, and the graph shown in the Web UI."""

    def __init__(self, index: SearchIndex) -> None:
        self.index = index

    def relations_for(self, doc_path: str, depth: int = 1) -> RelationsResult:
        """Links from and to a note, and up to ``depth`` hops further."""
        norm = normalize_doc_path(doc_path)
        self.index.sync(embed_seconds=0)
        with self.index.connection() as conn:
            if not conn.execute("SELECT 1 FROM docs WHERE path = ?", (norm,)).fetchone():
                self.index.vault.read(norm)  # raises DocNotFoundError
            direct = self.index.links_of(conn, [norm])
            seen = {(e.source, e.target, e.type) for e in direct}
            reached = {norm}
            level = {p for e in direct for p in (e.source, e.target) if e.exists} - reached
            extended: list[RelationEdgeInfo] = []
            for hop in range(2, depth + 1):
                reached |= level
                links = [
                    e
                    for e in self.index.links_of(conn, sorted(level))
                    if (e.source, e.target, e.type) not in seen
                ]
                seen |= {(e.source, e.target, e.type) for e in links}
                extended += [e.model_copy(update={"hop": hop}) for e in links]
                level = {p for e in links for p in (e.source, e.target) if e.exists} - reached

        return RelationsResult(
            path=norm,
            outgoing=[e for e in direct if e.source == norm],
            incoming=[e for e in direct if e.target == norm],
            extended=extended,
        )

    def build_graph(
        self,
        *,
        flatten: bool = False,
        include_hierarchy: bool = True,
        include_relations: bool = True,
        scope: Scope | None = None,
        directory: str = "",
        notes: list[KnowledgeDoc] | None = None,
    ) -> GraphData:
        """The notes and links to draw; ``notes`` replaces the choice by scope and directory."""
        norm_dir = normalize_dir_path(directory)
        docs = self.index.list_notes(norm_dir, scope) if notes is None else notes

        nodes: dict[str, GraphNode] = {}
        edges: list[GraphEdge] = []
        degree: dict[str, int] = {}

        def _bump(a: str, b: str) -> None:
            degree[a] = degree.get(a, 0) + 1
            degree[b] = degree.get(b, 0) + 1

        for doc in docs:
            nodes[doc.path] = GraphNode(
                id=doc.path,
                label=doc.title,
                kind="doc",
                path=doc.path,
                directory=doc.directory,
                scope=doc.scope,
                summary=doc.summary,
                tags=doc.tags,
                votes=doc.votes,
                needs_review=doc.votes.needs_review,
                origin_repo=doc.origin.repo if doc.origin else None,
            )

        if include_hierarchy and not flatten:
            dir_nodes_added: set[str] = set()

            def _ensure_dir_chain(dir_path: str) -> str | None:
                if not dir_path:
                    return None
                node_id = f"dir:{dir_path}"
                if node_id in dir_nodes_added:
                    return node_id
                dir_nodes_added.add(node_id)
                label = dir_path.rsplit("/", 1)[-1]
                parent_dir = posixpath.dirname(dir_path)
                nodes[node_id] = GraphNode(
                    id=node_id,
                    label=label,
                    kind="directory",
                    path=dir_path,
                    directory=parent_dir,
                )
                if parent_dir and (not norm_dir or parent_dir.startswith(norm_dir)):
                    parent_id = _ensure_dir_chain(parent_dir)
                    if parent_id:
                        edges.append(
                            GraphEdge(
                                source=parent_id,
                                target=node_id,
                                kind="hierarchy",
                                type="contains",
                            )
                        )
                        _bump(parent_id, node_id)
                return node_id

            for doc in docs:
                if doc.directory:
                    dir_id = _ensure_dir_chain(doc.directory)
                    if dir_id:
                        edges.append(
                            GraphEdge(
                                source=dir_id,
                                target=doc.path,
                                kind="hierarchy",
                                type="contains",
                            )
                        )
                        _bump(dir_id, doc.path)

        if include_relations:
            with self.index.connection() as conn:
                links = conn.execute(
                    "SELECT source, target, type, note FROM doc_edges ORDER BY source, rowid"
                ).fetchall()
                known = {row["path"] for row in conn.execute("SELECT path FROM docs")}
            for link in links:
                source, target = link["source"], link["target"]
                if source not in nodes or (target in known and target not in nodes):
                    continue  # hidden by the filters
                if target not in known:
                    label = target.rsplit("/", 1)[-1].removesuffix(".md")
                    folder = posixpath.dirname(target)
                    nodes[target] = GraphNode(
                        id=target, label=label, kind="missing", path=target, directory=folder
                    )
                edges.append(GraphEdge(kind="relation", broken=target not in known, **dict(link)))
                _bump(source, target)

        for nid, node in nodes.items():
            node.degree = degree.get(nid, 0)

        return GraphData(nodes=list(nodes.values()), edges=edges)
