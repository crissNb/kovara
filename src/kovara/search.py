"""Ranks notes for a query: keywords, optional embeddings, links, votes, freshness and lifecycle."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

from kovara.embeddings import similarities
from kovara.graph_rank import spread_relevance
from kovara.index import AMONG, SearchIndex, among
from kovara.lifecycle import (
    current_heads,
    inactive_reason,
    is_stale,
    parse_time,
    recency_multiplier,
)
from kovara.markdown import normalize_dir_path
from kovara.models import (
    KnowledgeDoc,
    Origin,
    RetrievalSource,
    Scope,
    SearchHit,
    WorkspaceIdentity,
)
from kovara.query import ParsedQuery, parse_query
from kovara.reranking import RERANKED, Reranker, blend
from kovara.workspace import detect_workspace, doc_matches_workspace, workspace_stack_overlap

_CANDIDATES = 250
# path, title, aliases, summary, tags, body, identifiers
_FIELD_WEIGHTS = "3.0, 6.0, 5.0, 3.5, 4.0, 1.0, 1.0"

# Tuned on the dev queries in evals/retrieval; see `python -m evals.retrieval.run`
_MIN_RELEVANCE = 0.2
_MIN_SHARE_OF_BEST = 0.35
# A note counts as semantically related when its similarity stands out from the rest of the vault
# by this many standard deviations. Absolute cosine values differ too much between models.
_RELATED_FROM = 2.0
_RELATED_FULLY = 4.5
_MIN_NOTES_FOR_STATISTICS = 10

_SCOPE_BOOST = {"global_same_origin": 1.06, "other_project_included": 0.85}
_PROJECT_BOOST = 1.18
_OUTDATED_FACTOR = 0.55

_LINK_WEIGHTS = {"depends_on": 1.0, "part_of": 0.85, "related": 0.7, "wikilink": 0.6}
_TAG_WEIGHT = 1.0  # for the rarest tags
_ENDORSEMENT = 0.5  # how much relevance received through links adds to a match
_MAX_LINKED_SHARE = 0.75  # notes that do not match themselves never outrank the best match

_TOKEN_RE = re.compile(r"[^\W_]{3,}")


@dataclass(slots=True)
class _Candidate:
    relevance: float
    section_id: int | None = None
    source: RetrievalSource = "match"
    linked_from: str | None = None


@dataclass(slots=True)
class _Filter:
    """SQL conditions on ``docs d``, applied before any LIMIT."""

    clauses: list[str] = field(default_factory=list)
    params: list[object] = field(default_factory=list)

    def add(self, clause: str, *params: object) -> None:
        self.clauses.append(clause)
        self.params += params

    @property
    def sql(self) -> str:
        return " AND ".join(self.clauses) or "1"


def _day_window(today: str) -> tuple[str, str]:
    """Return ``(today - 1 day, today + 1 day)`` covering UTC-midnight timezone offsets."""
    ref_day = date.fromisoformat(today)
    return (
        (ref_day - timedelta(days=1)).isoformat(),
        (ref_day + timedelta(days=1)).isoformat(),
    )


def _workspace_filter(
    conn: sqlite3.Connection,
    ws: WorkspaceIdentity | None,
    *,
    all_projects: bool,
    outdated: bool,
    today: str,
) -> _Filter:
    result = _Filter()
    if not all_projects:
        keys: list[str] = []
        if ws is not None:
            for row in conn.execute(
                "SELECT DISTINCT scope_key FROM docs WHERE scope_key IS NOT NULL"
            ):
                repo, commit, path, applies_to = json.loads(row["scope_key"])
                probe = KnowledgeDoc(
                    path="probe.md",
                    title="",
                    scope="project",
                    origin=Origin(repo=repo, root_commit=commit, path=path),
                    applies_to=applies_to,
                )
                if doc_matches_workspace(probe, ws)[0]:
                    keys.append(row["scope_key"])
        result.add(f"(d.scope_key IS NULL OR d.scope_key {AMONG})", among(keys))
    if not outdated:
        day_prev, day_next = _day_window(today)
        # Notes marked superseded stay in: a match on one leads to its replacement
        result.add("d.status IN ('active', 'superseded')")
        # Widen coarse SQL bounds by ±1 day so offset timestamps crossing UTC midnight are
        # checked accurately by inactive_reason() in _restrict_visible().
        result.add("(d.valid_until IS NULL OR substr(d.valid_until, 1, 10) >= ?)", day_prev)
        result.add("(d.valid_from IS NULL OR substr(d.valid_from, 1, 10) <= ?)", day_next)
    return result


def _coerce_as_of(value: datetime | date | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    return datetime(value.year, value.month, value.day, tzinfo=UTC)


def _restrict_visible(
    conn: sqlite3.Connection,
    index: SearchIndex,
    visible: _Filter,
    *,
    include_superseded: bool,
    today: str,
    validity_ref: datetime | date,
    doc_filter: Callable[[KnowledgeDoc], bool] | None,
) -> None:
    """Apply ``doc_filter`` and sub-day validity bounds before candidate scoring or PPR."""
    if doc_filter is not None:
        rows = conn.execute(f"SELECT d.* FROM docs d WHERE {visible.sql}", visible.params)
        allowed_ids: list[int] = []
        for row in rows:
            doc = index.row_to_doc(row)
            if (
                not include_superseded
                and doc.status == "active"
                and inactive_reason(doc, as_of=validity_ref) is not None
            ):
                continue
            if doc_filter(doc):
                allowed_ids.append(row["id"])
        visible.add(f"d.id {AMONG}", among(allowed_ids))
        return

    if include_superseded:
        return

    day_prev, day_next = _day_window(today)
    rows = conn.execute(
        f"""
        SELECT d.* FROM docs d
        WHERE {visible.sql} AND d.status = 'active'
          AND ((d.valid_from IS NOT NULL AND substr(d.valid_from, 1, 10) BETWEEN ? AND ?)
               OR (d.valid_until IS NOT NULL AND substr(d.valid_until, 1, 10) BETWEEN ? AND ?))
        """,
        (*visible.params, day_prev, day_next, day_prev, day_next),
    )
    excluded_ids = [
        row["id"]
        for row in rows
        if inactive_reason(index.row_to_doc(row), as_of=validity_ref) is not None
    ]
    if excluded_ids:
        visible.add(f"d.id NOT {AMONG}", among(excluded_ids))


def _add_requested_filters(
    result: _Filter,
    *,
    directory: str,
    tag: str | None,
    scope: Scope | None,
    kind: str | None,
    kinds: Iterable[str] | None,
    since: str | None,
) -> None:
    if norm_dir := normalize_dir_path(directory):
        literal = re.sub(r"([\\%_])", r"\\\1", norm_dir)
        result.add("(d.path LIKE ? ESCAPE '\\' OR d.path = ?)", f"{literal}/%", f"{norm_dir}.md")
    if tag and tag.strip():
        result.add("d.path IN (SELECT path FROM doc_tags WHERE tag = ?)", tag.strip().lower())
    if scope is not None:
        result.add("d.scope = ?", scope)
    if kind is not None:
        result.add("d.kind = ?", kind)
    if kinds is not None:
        kind_list = [k.strip().lower() for k in kinds if k and k.strip()]
        result.add(f"d.kind {AMONG}", among(kind_list))
    if since:
        try:
            day = date.fromisoformat(since[:10])
        except ValueError as exc:
            raise ValueError(f"since must be a day like YYYY-MM-DD, not {since!r}") from exc
        result.add("d.updated_at >= ?", day.isoformat())


def _keyword_scores(
    conn: sqlite3.Connection, query: ParsedQuery, visible: dict[int, str], where: _Filter
) -> dict[str, float]:
    """Score from 0 to 1: share of the query found, weighted by rarity, times relative BM25.

    Rarity is counted among the ``visible`` notes (id and path), so other projects do not influence it.
    """
    if not query.terms:
        return {}
    rows = conn.execute(
        f"""
        SELECT d.id, d.path, -bm25(docs_fts, {_FIELD_WEIGHTS}) AS score
        FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid
        WHERE docs_fts MATCH ? AND {where.sql}
        ORDER BY score DESC LIMIT {_CANDIDATES}
        """,
        (query.match, *where.params),
    ).fetchall()
    if not rows:
        return {}

    covered = dict.fromkeys((r["id"] for r in rows), 0.0)
    all_weights = 0.0
    for term in query.terms:
        matching = visible.keys() & (
            r[0] for r in conn.execute("SELECT rowid FROM docs_fts WHERE docs_fts MATCH ?", (term,))
        )
        weight = math.log(1 + len(visible) / (len(matching) + 1))
        all_weights += weight
        for doc_id in matching & covered.keys():
            covered[doc_id] += weight
    best = max(rows[0]["score"], 1e-9)
    return {
        r["path"]: covered[r["id"]] / all_weights * math.sqrt(max(r["score"], 0.0) / best)
        for r in rows
    }


def _semantic_scores(
    conn: sqlite3.Connection, model: str, query_vector: list[float], where: _Filter
) -> dict[str, tuple[float, int]]:
    """Score from 0 to 1 and best section per note, by how far its similarity stands out."""
    # Scanning all vectors once is much faster than looking up each section's vector in a join
    rows = conn.execute("SELECT text_hash, vector FROM embeddings WHERE model = ?", (model,))
    hashes, vectors = zip(*rows, strict=True) if (rows := rows.fetchall()) else ((), ())
    by_text = dict(zip(hashes, similarities(query_vector, vectors), strict=True))
    best: dict[str, tuple[float, int]] = {}
    for section_id, path, text_hash in conn.execute(
        f"""
        SELECT s.id, s.path, s.text_hash FROM docs d JOIN doc_sections s ON s.path = d.path
        WHERE {where.sql}
        """,
        where.params,
    ):
        similarity = by_text.get(text_hash)
        if similarity is not None and (path not in best or similarity > best[path][0]):
            best[path] = (similarity, section_id)

    count = len(best)
    if count < _MIN_NOTES_FOR_STATISTICS:
        return {p: (max(0.0, s), sid) for p, (s, sid) in best.items() if s >= 0.5}
    mean = math.fsum(s for s, _ in best.values()) / count
    spread = math.sqrt(math.fsum((s - mean) ** 2 for s, _ in best.values()) / count)
    if spread < 1e-6:
        return {}
    scores: dict[str, tuple[float, int]] = {}
    for path, (similarity, section_id) in best.items():
        z = (similarity - mean) / spread
        if z > _RELATED_FROM:
            score = min(1.0, (z - _RELATED_FROM) / (_RELATED_FULLY - _RELATED_FROM))
            scores[path] = (score, section_id)
    return scores


def _fuse(
    keyword: dict[str, float], semantic: dict[str, tuple[float, int]], vector_weight: float
) -> dict[str, _Candidate]:
    """Combine both scores as independent evidence: 1 - (1 - keyword) * (1 - semantic).

    A note that only one method finds keeps its full score, and unlike with reciprocal rank fusion
    a weak best match stays recognizably weak. evals/retrieval compares the alternatives.
    ``vector_weight`` above or below 0.5 makes keywords or embeddings count for less.
    """
    weight = min(max(vector_weight, 0.01), 0.99)
    keyword_trust = min(1.0, (1 - weight) / weight) if semantic else 1.0
    semantic_trust = min(1.0, weight / (1 - weight))
    fused: dict[str, _Candidate] = {}
    for path in keyword.keys() | semantic.keys():
        lexical = keyword.get(path, 0.0) * keyword_trust
        related, section_id = semantic.get(path, (0.0, None))
        related *= semantic_trust
        fused[path] = _Candidate(
            1 - (1 - lexical) * (1 - related), section_id if related > lexical else None
        )
    return fused


class _LinkGraph:
    """Links between visible notes, plus rare tags that connect the matches, read as needed."""

    def __init__(
        self, conn: sqlite3.Connection, visible: set[str], matches: Iterable[str]
    ) -> None:
        self.conn = conn
        self.visible = visible
        self.links: dict[str, dict[str, float]] = {}
        # Tags connect matches only: sharing a tag is no reason to show a note that does not match
        self.tags: dict[str, dict[str, float]] = {}
        for row in conn.execute(
            f"""
            SELECT t.path, t.tag, (SELECT COUNT(*) FROM doc_tags a WHERE a.tag = t.tag) AS notes
            FROM doc_tags t WHERE t.path {AMONG}
            """,
            (among(matches),),
        ):
            rarity = math.log(max(1.0, len(visible) / row["notes"])) / math.log(len(visible) + 1)
            if rarity > 0:
                tag = f"#{row['tag']}"
                self.tags.setdefault(row["path"], {})[tag] = _TAG_WEIGHT * rarity
                self.tags.setdefault(tag, {})[row["path"]] = _TAG_WEIGHT * rarity

    def neighbours(self, nodes: Iterable[str]) -> dict[str, dict[str, float]]:
        wanted = list(nodes)
        found = {n: dict(self.tags.get(n, {})) for n in wanted}
        for row in self.conn.execute(
            f"""
            SELECT source, target, type FROM doc_edges
            WHERE (source {AMONG} OR target {AMONG}) AND type {AMONG}
            """,
            (among(wanted), among(wanted), among(_LINK_WEIGHTS)),
        ):
            ends = (row["source"], row["target"])
            if ends[0] == ends[1] or not self.visible.issuperset(ends):
                continue
            weight = _LINK_WEIGHTS[row["type"]]
            for here, there in (ends, ends[::-1]):
                if here in found:
                    found[here][there] = max(weight, found[here].get(there, 0.0))
        self.links.update(found)
        return found


def _follow_links(
    conn: sqlite3.Connection, candidates: dict[str, _Candidate], visible: set[str]
) -> None:
    """Rank matches that are linked to each other higher, and add notes linked to the matches."""
    if not candidates:
        return
    seeds = {p: c.relevance for p, c in candidates.items()}
    best = max(seeds.values())
    graph = _LinkGraph(conn, visible, seeds)
    for path, received in spread_relevance(seeds, graph.neighbours).items():
        if path in seeds:
            candidates[path].relevance += _ENDORSEMENT * received
        elif path in visible and received >= _MIN_RELEVANCE:
            via = max(
                (n for n in graph.links[path] if n in visible),
                key=lambda n: graph.links[path][n] * candidates.get(n, _Candidate(0.0)).relevance,
            )
            candidates[path] = _Candidate(
                min(received, _MAX_LINKED_SHARE * best), source="linked", linked_from=via
            )


def _load_docs(
    conn: sqlite3.Connection, index: SearchIndex, paths: Iterable[str], where: _Filter
) -> dict[str, tuple[KnowledgeDoc, int]]:
    rows = conn.execute(
        f"SELECT d.* FROM docs d WHERE d.path {AMONG} AND {where.sql}",
        (among(paths), *where.params),
    )
    return {r["path"]: (index.row_to_doc(r), r["relation_count"]) for r in rows}


def _replacements(conn: sqlite3.Connection, where: _Filter) -> dict[str, str]:
    pairs = [
        (r["source"], r["target"])
        for r in conn.execute("SELECT source, target FROM doc_edges WHERE type = 'supersedes'")
    ]
    if not pairs:
        return {}
    newer = {source for source, _ in pairs}
    current = {
        r["path"]
        for r in conn.execute(
            f"""
            SELECT d.path FROM docs d
            WHERE d.path {AMONG} AND {where.sql} AND d.status = 'active'
            """,
            (among(newer), *where.params),
        )
    }
    return current_heads(pairs, current.__contains__)


def _redirect_to_replacements(
    candidates: dict[str, _Candidate], replacements: dict[str, str]
) -> None:
    """Hide superseded notes, but let their matches lead to the note that replaced them."""
    for old in [p for p in candidates if p in replacements]:
        outdated = candidates.pop(old)
        head = replacements[old]
        relevance = outdated.relevance * 0.95
        if head not in candidates or candidates[head].relevance < relevance:
            if head in candidates:
                candidates[head].relevance = relevance
            else:
                candidates[head] = _Candidate(relevance, source="replacement", linked_from=old)


def _contradictions(
    conn: sqlite3.Connection, paths: list[str], visible: set[str]
) -> dict[str, list[str]]:
    """Notes that contradict each other, whichever of the two says so."""
    found: dict[str, list[str]] = {}
    for row in conn.execute(
        f"""
        SELECT DISTINCT source, target FROM doc_edges
        WHERE type = 'contradicts' AND (source {AMONG} OR target {AMONG})
        ORDER BY source, target
        """,
        (among(paths),) * 2,
    ):
        if visible.issuperset(row):
            found.setdefault(row["source"], []).append(row["target"])
            found.setdefault(row["target"], []).append(row["source"])
    return {path: list(dict.fromkeys(others)) for path, others in found.items()}


def _recent_key(item: tuple[float, KnowledgeDoc, str]) -> tuple[bool, float, float, str]:
    """Order newest parsed timestamp first (handling mixed UTC/offsets), then score, then path."""
    score, doc, _ = item
    raw_ts = doc.occurred_at or doc.valid_from or doc.verified_at or doc.updated_at
    dt = parse_time(raw_ts)
    if dt is None:
        return (True, 0.0, -score, doc.path)
    return (False, -dt.timestamp(), -score, doc.path)


def _scope_match(doc: KnowledgeDoc, ws: WorkspaceIdentity | None) -> tuple[str, float]:
    eligible, reason = doc_matches_workspace(doc, ws)
    if not eligible:
        reason = "other_project_included"
    boost = _PROJECT_BOOST if reason.startswith("project_") else _SCOPE_BOOST.get(reason, 1.0)
    if doc.scope == "global" and ws is not None:
        boost *= 1 + min(0.12, 0.04 * workspace_stack_overlap(doc, ws))
    return reason, boost


def _snippets(conn: sqlite3.Connection, query: ParsedQuery, paths: list[str]) -> dict[str, str]:
    """Body excerpts around a match; notes that match only elsewhere are left out."""
    if not query.terms or not paths:
        return {}
    rows = conn.execute(
        f"""
        SELECT d.path, snippet(docs_fts, 5, char(1), char(2), '…', 24) AS text
        FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid
        WHERE docs_fts MATCH ? AND d.path {AMONG}
        """,
        (query.match, among(paths)),
    )
    return {
        r["path"]: " ".join(r["text"].replace("\x01", "").replace("\x02", "").split())
        for r in rows
        if "\x01" in r["text"]
    }


def _openings(conn: sqlite3.Connection, paths: list[str]) -> dict[str, str]:
    """The first words of the given notes."""
    rows = conn.execute(
        f"""
        SELECT d.path, substr(f.body, 1, 1000) AS text
        FROM docs d JOIN docs_fts f ON f.rowid = d.id WHERE d.path {AMONG}
        """,
        (among(paths),),
    )
    return {r["path"]: _shorten(r["text"]) for r in rows}


def _sections(
    conn: sqlite3.Connection, query: ParsedQuery, chosen: dict[str, int | None]
) -> dict[str, sqlite3.Row]:
    """The section of each note that matches best."""
    columns = "s.id, s.path, s.breadcrumb, s.start_line, s.end_line"
    found: dict[str, sqlite3.Row] = {}
    if query.terms and chosen:
        for row in conn.execute(
            f"""
            SELECT {columns} FROM sections_fts JOIN doc_sections s ON s.id = sections_fts.rowid
            WHERE sections_fts MATCH ? AND s.path {AMONG}
            ORDER BY bm25(sections_fts, 0.0, 3.0, 1.0, 1.0)
            """,
            (query.match, among(chosen)),
        ):
            found.setdefault(row["path"], row)
    if ids := [section_id for section_id in chosen.values() if section_id is not None]:
        for row in conn.execute(
            f"SELECT {columns} FROM doc_sections s WHERE s.id {AMONG}", (among(ids),)
        ):
            found[row["path"]] = row
    return found


def _shorten(text: str, limit: int = 180) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _rerank(
    conn: sqlite3.Connection,
    reranker: Reranker,
    query: str,
    parsed: ParsedQuery,
    ranked: list[tuple[float, KnowledgeDoc, str]],
    candidates: dict[str, _Candidate],
) -> list[tuple[float, KnowledgeDoc, str]]:
    """Correct the relevance of the best matches; workspace, votes and age keep their effect."""
    best, rest = ranked[:RERANKED], ranked[RERANKED:]
    if len(best) < 2:
        return ranked
    paths = [doc.path for _, doc, _ in best]
    sections = _sections(conn, parsed, {p: candidates[p].section_id for p in paths})
    bodies = {
        r["path"]: f"{r['breadcrumb']}: {r['body']}"
        for r in conn.execute(
            f"SELECT path, breadcrumb, body FROM sections_fts WHERE rowid {AMONG}",
            (among([s["id"] for s in sections.values()]),),
        )
    }
    bodies = _openings(conn, [p for p in paths if p not in bodies]) | bodies
    passages = [f"{doc.title}. {doc.summary} {bodies.get(doc.path, '')}" for _, doc, _ in best]
    answers = reranker.relevances(query, passages)
    if answers is None:
        return ranked
    corrected = []
    for rank, ((score, doc, reason), answer) in enumerate(zip(best, answers, strict=True), 1):
        relevance = candidates[doc.path].relevance
        better = score * blend(rank, relevance, answer) / relevance
        corrected.append((round(better, 4), doc, reason))
    corrected.sort(key=lambda r: -r[0])
    lowest = corrected[-1][0]
    return corrected + [(min(score, lowest), doc, reason) for score, doc, reason in rest]


def search(
    index: SearchIndex,
    query: str,
    *,
    cwd: str | Path | None = None,
    workspace: WorkspaceIdentity | None = None,
    limit: int = 8,
    include_all_projects: bool = False,
    include_superseded: bool = False,
    directory: str = "",
    tag: str | None = None,
    scope_filter: Scope | None = None,
    kind: str | None = None,
    kinds: Iterable[str] | None = None,
    since: str | None = None,
    mode: str = "auto",
    min_relevance: float = _MIN_RELEVANCE,
    rerank: bool = True,
    sort: Literal["relevance", "recent"] = "relevance",
    as_of: datetime | date | None = None,
    doc_filter: Callable[[KnowledgeDoc], bool] | None = None,
    score_multiplier: Callable[[KnowledgeDoc, float], float] | None = None,
) -> list[SearchHit]:
    """Return the best notes for ``query``, or every note in scope for an empty query.

    Superseded, expired, retracted and archived notes are left out unless ``include_superseded``
    is set. ``mode="fts"`` turns off semantic search and the reranker.
    """
    if sort not in ("relevance", "recent"):
        raise ValueError(f"sort must be 'relevance' or 'recent', not {sort!r}")
    index.sync()
    now_dt = _coerce_as_of(as_of) or index._clock_now() or datetime.now(UTC)
    validity_ref: datetime | date = as_of if as_of is not None else now_dt
    today = now_dt.date().isoformat()
    ws = workspace or (detect_workspace(cwd) if cwd is not None else None)
    parsed = parse_query(query)
    browsing = not query.strip()
    use_embeddings = mode != "fts" and not browsing and index.embedder.model_id != "none"
    query_vector = index.embedder.embed_query(query.strip()) if use_embeddings else None
    opened_counts = (
        index.usage.opened_totals(index.config.recency.reinforcement_window_days, as_of=now_dt)
        if index.config.recency.mode == "decay"
        else {}
    )

    with index.connection() as conn:
        visible = _workspace_filter(
            conn,
            ws,
            all_projects=include_all_projects,
            outdated=include_superseded,
            today=today,
        )
        _restrict_visible(
            conn,
            index,
            visible,
            include_superseded=include_superseded,
            today=today,
            validity_ref=validity_ref,
            doc_filter=doc_filter,
        )
        where = _Filter(list(visible.clauses), list(visible.params))
        replacements = _replacements(conn, visible)
        _add_requested_filters(
            where,
            directory=directory,
            tag=tag,
            scope=scope_filter,
            kind=kind,
            kinds=kinds,
            since=since,
        )
        visible_notes = {
            r["id"]: r["path"]
            for r in conn.execute(
                f"SELECT d.id, d.path FROM docs d WHERE {visible.sql}", visible.params
            )
        }
        if browsing:
            browse_limit = max(500, limit)
            order_sql = (
                "COALESCE(d.occurred_at, d.valid_from, d.verified_at, d.updated_at, '') DESC, d.path"
                if sort == "recent"
                else "d.path"
            )
            rows = conn.execute(
                f"SELECT d.path FROM docs d WHERE {where.sql} ORDER BY {order_sql} LIMIT ?",
                (*where.params, browse_limit),
            )
            candidates = {r["path"]: _Candidate(0.5) for r in rows}
        else:
            keyword = _keyword_scores(conn, parsed, visible_notes, where)
            semantic = (
                _semantic_scores(conn, index.embedder.model_id, query_vector, where)
                if query_vector
                else {}
            )
            candidates = _fuse(keyword, semantic, index.config.embeddings.vector_weight)
            best = max((c.relevance for c in candidates.values()), default=0.0)
            floor = max(min_relevance, best * _MIN_SHARE_OF_BEST)
            candidates = {p: c for p, c in candidates.items() if c.relevance >= floor}
            _follow_links(conn, candidates, set(visible_notes.values()))
        if not include_superseded:
            _redirect_to_replacements(candidates, replacements)

        docs = _load_docs(conn, index, candidates, where)
        ranked: list[tuple[float, KnowledgeDoc, str]] = []
        for path, (doc, _) in docs.items():
            if doc.status == "superseded" and not include_superseded:
                continue
            reason, boost = _scope_match(doc, ws)
            outdated = path in replacements or inactive_reason(doc, as_of=validity_ref) is not None
            recency = recency_multiplier(
                doc,
                index.config.recency,
                grace_days=index.config.freshness.grace_days,
                as_of=now_dt,
                opened_count=opened_counts.get(path, 0),
            )
            score = (
                candidates[path].relevance
                * boost
                * doc.votes.quality_multiplier
                * recency
                * (_OUTDATED_FACTOR if outdated else 1.0)
            )
            if score_multiplier is not None:
                score *= score_multiplier(doc, score)
            ranked.append((round(score, 4), doc, reason))
        if sort == "recent":
            ranked.sort(key=_recent_key)
        else:
            ranked.sort(key=lambda r: (-r[0], -r[1].votes.net, r[1].path))
            if index.reranker and rerank and mode != "fts" and not browsing:
                ranked = _rerank(conn, index.reranker, query.strip(), parsed, ranked, candidates)
        ranked = ranked[: max(1, limit)]

        paths = [doc.path for _, doc, _ in ranked]
        snippets = {doc.path: doc.summary for _, doc, _ in ranked if doc.summary}
        snippets |= _snippets(conn, parsed, paths)
        snippets |= _openings(conn, [p for p in paths if p not in snippets])
        contradictions = _contradictions(conn, paths, set(visible_notes.values()))
        sections = _sections(conn, parsed, {p: candidates[p].section_id for p in paths})

    hits: list[SearchHit] = []
    for score, doc, reason in ranked:
        candidate = candidates[doc.path]
        section = sections.get(doc.path)
        hits.append(
            SearchHit(
                path=doc.path,
                title=doc.title,
                summary=doc.summary,
                kind=doc.kind,
                snippet=snippets[doc.path].removeprefix(f"# {doc.title} "),
                score=score,
                scope=doc.scope,
                scope_reason=reason,
                retrieval_source=candidate.source,
                linked_from=candidate.linked_from,
                contradicted_by=contradictions.get(doc.path, []),
                tags=doc.tags,
                votes=doc.votes,
                needs_review=doc.votes.needs_review,
                disputed=doc.votes.disputed,
                relation_count=docs[doc.path][1],
                origin_repo=doc.origin.repo if doc.origin else None,
                section_breadcrumb=section["breadcrumb"] if section else None,
                section_lines=(section["start_line"], section["end_line"]) if section else None,
                superseded_by=replacements.get(doc.path),
                inactive=inactive_reason(doc, as_of=validity_ref),
                updated_at=doc.updated_at,
                verified_at=doc.verified_at,
                occurred_at=doc.occurred_at,
                stale=is_stale(doc, index.config.freshness.grace_days, as_of=now_dt),
            )
        )
    return hits


def find_neighbours(
    index: SearchIndex,
    *,
    title: str,
    summary: str = "",
    tags: list[str] | None = None,
    exclude_path: str | None = None,
    cwd: str | Path | None = None,
    limit: int = 5,
) -> list[SearchHit]:
    """The closest existing notes to a new one, even if they only share a few words with it."""
    query = " ".join((title, summary, *(tags or [])))
    hits = search(index, query, cwd=cwd, limit=limit + 1, min_relevance=0.02, rerank=False)
    return [h for h in hits if h.path != exclude_path and h.retrieval_source == "match"][:limit]


def find_similar(
    index: SearchIndex,
    *,
    title: str,
    summary: str = "",
    tags: list[str] | None = None,
    exclude_path: str | None = None,
    cwd: str | Path | None = None,
    limit: int = 3,
) -> list[SearchHit]:
    """Find notes whose title, summary and tags largely repeat those of a new note."""

    def words(*texts: str) -> set[str]:
        return {w.lower() for text in texts for w in _TOKEN_RE.findall(text)}

    wanted = words(title, summary, *(tags or []))
    if not wanted:
        return []
    query = " ".join((title, summary, *(tags or [])))
    similar: list[SearchHit] = []
    for hit in search(
        index, query, cwd=cwd, limit=limit + 4, include_all_projects=True, rerank=False
    ):
        found = words(hit.title, hit.summary, *hit.tags)
        overlap = len(wanted & found) / len(wanted | found)
        same_title = hit.title.strip().lower() == title.strip().lower()
        if hit.path != exclude_path and (overlap >= 0.45 or same_title):
            similar.append(hit)
    return similar[:limit]
