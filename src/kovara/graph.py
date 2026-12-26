"""Unified hierarchy + semantic relation graph engine for Kovara."""

from __future__ import annotations

import posixpath
from collections import deque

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
from kovara.vault import Vault


class KnowledgeGraph:
    """Computes semantic relations, backlinks, N-hop neighborhoods, and visual graphs."""

    def __init__(self, vault: Vault) -> None:
        self.vault = vault

    @staticmethod
    def _build_stem_map(doc_map: dict[str, KnowledgeDoc]) -> dict[str, list[str]]:
        stem_map: dict[str, list[str]] = {}
        for p in doc_map:
            stem = p.rsplit("/", 1)[-1].removesuffix(".md").lower().replace("_", "-")
            stem_map.setdefault(stem, []).append(p)
        return stem_map

    @staticmethod
    def _resolve_target(
        raw_target: str,
        doc_map: dict[str, KnowledgeDoc],
        stem_map: dict[str, list[str]],
    ) -> tuple[str, list[str]]:
        """Resolve exact path or unambiguous stem. Returns (resolved_target, ambiguous_matches)."""
        if raw_target in doc_map:
            return raw_target, []
        if "/" not in raw_target:
            stem = raw_target.removesuffix(".md").lower().replace("_", "-")
            matches = stem_map.get(stem, [])
            if len(matches) == 1:
                return matches[0], []
            if len(matches) > 1:
                return raw_target, sorted(matches)
        return raw_target, []

    def _collect_doc_edges(
        self,
        doc: KnowledgeDoc,
        doc_map: dict[str, KnowledgeDoc],
        stem_map: dict[str, list[str]],
    ) -> list[RelationEdgeInfo]:
        edges: list[RelationEdgeInfo] = []
        seen: set[tuple[str, str]] = set()
        explicit_targets: set[str] = set()

        for rel in doc.relations:
            resolved_target, _ = self._resolve_target(rel.target, doc_map, stem_map)
            explicit_targets.add(resolved_target)
            key = (resolved_target, rel.type)
            if key in seen:
                continue
            seen.add(key)
            target_doc = doc_map.get(resolved_target)
            edges.append(
                RelationEdgeInfo(
                    source=doc.path,
                    target=resolved_target,
                    type=rel.type,
                    note=rel.note,
                    origin_kind="frontmatter",
                    exists=target_doc is not None,
                    target_title=target_doc.title if target_doc else None,
                    source_title=doc.title,
                    hop=1,
                )
            )

        for raw_target in doc.inline_links:
            resolved_target, _ = self._resolve_target(raw_target, doc_map, stem_map)
            if resolved_target in explicit_targets or resolved_target == doc.path:
                continue
            key = (resolved_target, "wikilink")
            if key in seen:
                continue
            seen.add(key)
            target_doc = doc_map.get(resolved_target)
            edges.append(
                RelationEdgeInfo(
                    source=doc.path,
                    target=resolved_target,
                    type="wikilink",
                    origin_kind="inline",
                    exists=target_doc is not None,
                    target_title=target_doc.title if target_doc else None,
                    source_title=doc.title,
                    hop=1,
                )
            )
        return edges

    def build_adjacency(
        self,
        docs: list[KnowledgeDoc] | None = None,
    ) -> tuple[
        dict[str, list[RelationEdgeInfo]],
        dict[str, list[RelationEdgeInfo]],
        list[tuple[str, str, list[str]]],
    ]:
        """Single-pass O(N) adjacency map + ambiguous link findings across all docs."""
        loaded = docs if docs is not None else self.vault.list_docs()
        doc_map = {d.path: d for d in loaded}
        stem_map = self._build_stem_map(doc_map)

        outgoing_by_doc: dict[str, list[RelationEdgeInfo]] = {}
        incoming_by_doc: dict[str, list[RelationEdgeInfo]] = {p: [] for p in doc_map}
        ambiguous: list[tuple[str, str, list[str]]] = []

        for doc in loaded:
            for raw_target in (*[r.target for r in doc.relations], *doc.inline_links):
                _, amb = self._resolve_target(raw_target, doc_map, stem_map)
                if amb:
                    ambiguous.append((doc.path, raw_target, amb))

            edges = self._collect_doc_edges(doc, doc_map, stem_map)
            outgoing_by_doc[doc.path] = edges
            for edge in edges:
                if edge.target in incoming_by_doc:
                    incoming_by_doc[edge.target].append(edge)

        return outgoing_by_doc, incoming_by_doc, ambiguous

    def relations_for(
        self,
        doc_path: str,
        depth: int = 1,
        *,
        docs: list[KnowledgeDoc] | None = None,
    ) -> RelationsResult:
        """Find outgoing relations, incoming backlinks, and optional N-hop connections."""
        norm = normalize_doc_path(doc_path)
        loaded = docs if docs is not None else self.vault.list_docs()
        doc_map = {d.path: d for d in loaded}
        if norm not in doc_map:
            self.vault.read(norm)  # raises DocNotFoundError

        outgoing_by_doc, incoming_by_doc, _ = self.build_adjacency(loaded)
        direct_out = outgoing_by_doc.get(norm, [])
        direct_in = incoming_by_doc.get(norm, [])

        extended: list[RelationEdgeInfo] = []
        if depth > 1:
            visited: set[str] = {norm}
            queue: deque[tuple[str, int]] = deque()
            for edge in direct_out:
                if edge.exists and edge.target not in visited:
                    visited.add(edge.target)
                    queue.append((edge.target, 1))
            for edge in direct_in:
                if edge.source not in visited:
                    visited.add(edge.source)
                    queue.append((edge.source, 1))

            seen_ext: set[tuple[str, str, str]] = {
                (e.source, e.target, e.type) for e in (*direct_out, *direct_in)
            }
            while queue:
                cur_path, cur_hop = queue.popleft()
                if cur_hop >= depth:
                    continue
                next_hop = cur_hop + 1
                neighbors = outgoing_by_doc.get(cur_path, []) + incoming_by_doc.get(cur_path, [])
                for edge in neighbors:
                    sig = (edge.source, edge.target, edge.type)
                    if sig not in seen_ext:
                        seen_ext.add(sig)
                        extended.append(edge.model_copy(update={"hop": next_hop}))
                    other = edge.target if edge.source == cur_path else edge.source
                    if other in doc_map and other not in visited:
                        visited.add(other)
                        queue.append((other, next_hop))

        return RelationsResult(
            path=norm,
            outgoing=direct_out,
            incoming=direct_in,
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
    ) -> GraphData:
        """Build the graph payload for CLI export and interactive Web UI visualization."""
        norm_dir = normalize_dir_path(directory)
        all_docs = self.vault.list_docs(norm_dir)
        docs = [d for d in all_docs if scope is None or d.scope == scope]
        doc_map = {d.path: d for d in docs}
        stem_map = self._build_stem_map(doc_map)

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
            seen_rel_edges: set[tuple[str, str, str]] = set()
            for doc in docs:
                for rel_edge in self._collect_doc_edges(doc, doc_map, stem_map):
                    if rel_edge.target not in doc_map:
                        continue
                    sig = (rel_edge.source, rel_edge.target, rel_edge.type)
                    if sig in seen_rel_edges:
                        continue
                    seen_rel_edges.add(sig)
                    edges.append(
                        GraphEdge(
                            source=rel_edge.source,
                            target=rel_edge.target,
                            kind="relation",
                            type=rel_edge.type,
                            note=rel_edge.note,
                            broken=False,
                        )
                    )
                    _bump(rel_edge.source, rel_edge.target)

        for nid, node in nodes.items():
            node.degree = degree.get(nid, 0)

        return GraphData(nodes=list(nodes.values()), edges=edges)
