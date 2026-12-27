"""Ranks notes for a query: keywords, optional embeddings, links, votes, freshness and lifecycle."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import statistics
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from kovara.embeddings import dot, unpack_vector
from kovara.index import SearchIndex
from kovara.lifecycle import current_heads, inactive_reason
from kovara.markdown import normalize_dir_path
from kovara.models import KnowledgeDoc, Origin, Scope, SearchHit, WorkspaceIdentity
from kovara.query import ParsedQuery, parse_query
from kovara.workspace import detect_workspace, doc_matches_workspace, workspace_stack_overlap

_CANDIDATES = 250
_FIELD_WEIGHTS = "3.0, 6.0, 3.5, 4.0, 1.0, 1.0"  # path, title, summary, tags, body, identifiers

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
_GRAPH_TYPES = ("depends_on", "part_of", "related", "wikilink")

_TOKEN_RE = re.compile(r"[^\W_]{3,}")


@dataclass(slots=True)
class _Candidate:
    relevance: float
    section_id: int | None = None
    hint: str | None = None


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


def _marks(values: Iterable[object]) -> str:
    return ",".join("?" for _ in values)


def _workspace_filter(
    conn: sqlite3.Connection, ws: WorkspaceIdentity | None, *, all_projects: bool, outdated: bool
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
        result.add(f"(d.scope_key IS NULL OR d.scope_key IN ({_marks(keys)}))", *keys)
    if not outdated:
        today = date.today().isoformat()
        # Notes marked superseded stay in: a match on one leads to its replacement
        result.add("d.status IN ('active', 'superseded')")
        result.add("(d.valid_until IS NULL OR substr(d.valid_until, 1, 10) >= ?)", today)
        result.add("(d.valid_from IS NULL OR substr(d.valid_from, 1, 10) <= ?)", today)
    return result


def _add_requested_filters(
    result: _Filter, *, directory: str, tag: str | None, scope: Scope | None, since: str | None
) -> None:
    if norm_dir := normalize_dir_path(directory):
        literal = re.sub(r"([\\%_])", r"\\\1", norm_dir)
        result.add("(d.path LIKE ? ESCAPE '\\' OR d.path = ?)", f"{literal}/%", f"{norm_dir}.md")
    if tag and tag.strip():
        result.add("d.path IN (SELECT path FROM doc_tags WHERE tag = ?)", tag.strip().lower())
    if scope is not None:
        result.add("d.scope = ?", scope)
    if since:
        result.add("d.updated_at >= ?", date.fromisoformat(since[:10]).isoformat())


def _keyword_scores(
    conn: sqlite3.Connection, query: ParsedQuery, visible: _Filter, where: _Filter
) -> dict[str, float]:
    """Score from 0 to 1: share of the query found, weighted by rarity, times relative BM25.

    Rarity is counted among the ``visible`` notes, so other projects do not influence it.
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

    ids = {
        r[0] for r in conn.execute(f"SELECT d.id FROM docs d WHERE {visible.sql}", visible.params)
    }
    covered = dict.fromkeys((r["id"] for r in rows), 0.0)
    all_weights = 0.0
    for term in query.terms:
        matching = ids.intersection(
            r[0] for r in conn.execute("SELECT rowid FROM docs_fts WHERE docs_fts MATCH ?", (term,))
        )
        weight = math.log(1 + len(ids) / (len(matching) + 1))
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
    norm = math.sqrt(sum(x * x for x in query_vector)) or 1.0
    unit = [x / norm for x in query_vector]
    best: dict[str, tuple[float, int]] = {}
    for row in conn.execute(
        f"""
        SELECT s.id, s.path, e.vector
        FROM doc_sections s
        JOIN docs d ON d.path = s.path
        JOIN embeddings e ON e.text_hash = s.text_hash AND e.model = ?
        WHERE {where.sql}
        """,
        (model, *where.params),
    ):
        similarity = dot(unit, unpack_vector(row["vector"]))
        if row["path"] not in best or similarity > best[row["path"]][0]:
            best[row["path"]] = (similarity, row["id"])

    similarities = [s for s, _ in best.values()]
    if len(similarities) < _MIN_NOTES_FOR_STATISTICS:
        return {p: (max(0.0, s), sid) for p, (s, sid) in best.items() if s >= 0.5}
    mean, spread = statistics.fmean(similarities), statistics.pstdev(similarities)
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


def _add_neighbours(conn: sqlite3.Connection, candidates: dict[str, _Candidate]) -> None:
    """Let the best matches pull in the notes they link to."""
    seeds = sorted(candidates.items(), key=lambda kv: kv[1].relevance, reverse=True)[:5]
    boosts: dict[str, tuple[float, str]] = {}
    for seed, candidate in seeds:
        edges = conn.execute(
            f"""
            SELECT source, target, type FROM doc_edges
            WHERE (source = ? OR target = ?) AND type IN ({_marks(_GRAPH_TYPES)})
            """,
            (seed, seed, *_GRAPH_TYPES),
        ).fetchall()
        share = 0.35 * candidate.relevance / math.sqrt(max(1, len(edges)))
        for edge in edges:
            other = edge["target"] if edge["source"] == seed else edge["source"]
            if other != seed and share > boosts.get(other, (0.0, ""))[0]:
                boosts[other] = (share, f"Linked via {edge['type']} from {seed}")
    for path, (boost, hint) in boosts.items():
        if path in candidates:
            candidates[path].relevance += boost * 0.25
        else:
            candidates[path] = _Candidate(boost, hint=hint)


def _load_docs(
    conn: sqlite3.Connection, index: SearchIndex, paths: Iterable[str], where: _Filter
) -> dict[str, tuple[KnowledgeDoc, int]]:
    wanted = list(paths)
    rows = conn.execute(
        f"SELECT d.* FROM docs d WHERE d.path IN ({_marks(wanted)}) AND {where.sql}",
        (*wanted, *where.params),
    )
    return {r["path"]: (index.row_to_doc(r), r["relation_count"]) for r in rows}


def _replacements(conn: sqlite3.Connection, where: _Filter) -> dict[str, str]:
    pairs = [
        (r["source"], r["target"])
        for r in conn.execute("SELECT source, target FROM doc_edges WHERE type = 'supersedes'")
    ]
    if not pairs:
        return {}
    newer = sorted({source for source, _ in pairs})
    current = {
        r["path"]
        for r in conn.execute(
            f"""
            SELECT d.path FROM docs d
            WHERE d.path IN ({_marks(newer)}) AND {where.sql} AND d.status = 'active'
            """,
            (*newer, *where.params),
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
            hint = None if head in candidates else f"Replaces {old}, which matches the query"
            candidates[head] = _Candidate(relevance, hint=hint)


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return None
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


def _freshness(doc: KnowledgeDoc, grace_days: int) -> float:
    """Decay gently toward 0.85 once a note has not been verified for ``grace_days``."""
    anchor = _parse_iso(doc.verified_at) or _parse_iso(doc.updated_at)
    if doc.pinned or anchor is None:
        return 1.0
    overdue = (datetime.now(UTC) - anchor).total_seconds() / 86400 - grace_days
    return 1.0 if overdue <= 0 else 0.85 + 0.15 * math.exp(-overdue / 180)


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
        SELECT d.path, snippet(docs_fts, 4, char(1), char(2), '…', 24) AS text
        FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid
        WHERE docs_fts MATCH ? AND d.path IN ({_marks(paths)})
        """,
        (query.match, *paths),
    )
    return {
        r["path"]: " ".join(r["text"].replace("\x01", "").replace("\x02", "").split())
        for r in rows
        if "\x01" in r["text"]
    }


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
            WHERE sections_fts MATCH ? AND s.path IN ({_marks(chosen)})
            ORDER BY bm25(sections_fts, 0.0, 3.0, 1.0, 1.0)
            """,
            (query.match, *chosen),
        ):
            found.setdefault(row["path"], row)
    if ids := [section_id for section_id in chosen.values() if section_id is not None]:
        for row in conn.execute(
            f"SELECT {columns} FROM doc_sections s WHERE s.id IN ({_marks(ids)})", ids
        ):
            found[row["path"]] = row
    return found


def _shorten(text: str, limit: int = 180) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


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
    since: str | None = None,
    mode: str = "auto",
) -> list[SearchHit]:
    """Return the best notes for ``query``, or every note in scope for an empty query.

    Superseded, expired, retracted and archived notes are left out unless ``include_superseded``
    is set. ``mode="fts"`` turns off semantic search.
    """
    index.sync()
    ws = workspace or (detect_workspace(cwd) if cwd is not None else None)
    parsed = parse_query(query)
    browsing = not query.strip()
    use_embeddings = mode != "fts" and not browsing and index.embedder.model_id != "none"
    query_vector = index.embedder.embed_query(query.strip()) if use_embeddings else None

    with index.connection() as conn:
        visible = _workspace_filter(
            conn, ws, all_projects=include_all_projects, outdated=include_superseded
        )
        where = _Filter(list(visible.clauses), list(visible.params))
        replacements = _replacements(conn, visible)
        _add_requested_filters(
            where, directory=directory, tag=tag, scope=scope_filter, since=since
        )
        if browsing:
            rows = conn.execute(
                f"SELECT d.path FROM docs d WHERE {where.sql} ORDER BY d.path LIMIT 500",
                where.params,
            )
            candidates = {r["path"]: _Candidate(0.5) for r in rows}
        else:
            keyword = _keyword_scores(conn, parsed, visible, where)
            semantic = (
                _semantic_scores(conn, index.embedder.model_id, query_vector, where)
                if query_vector
                else {}
            )
            candidates = _fuse(keyword, semantic, index.config.embeddings.vector_weight)
            best = max((c.relevance for c in candidates.values()), default=0.0)
            floor = max(_MIN_RELEVANCE, best * _MIN_SHARE_OF_BEST)
            candidates = {p: c for p, c in candidates.items() if c.relevance >= floor}
            _add_neighbours(conn, candidates)
        if not include_superseded:
            _redirect_to_replacements(candidates, replacements)

        docs = _load_docs(conn, index, candidates, where)
        ranked: list[tuple[float, KnowledgeDoc, str]] = []
        for path, (doc, _) in docs.items():
            if doc.status == "superseded" and not include_superseded:
                continue
            reason, boost = _scope_match(doc, ws)
            outdated = path in replacements or inactive_reason(doc) is not None
            score = (
                candidates[path].relevance
                * boost
                * doc.votes.quality_multiplier
                * _freshness(doc, index.config.freshness.grace_days)
                * (_OUTDATED_FACTOR if outdated else 1.0)
            )
            ranked.append((round(score, 4), doc, reason))
        ranked.sort(key=lambda r: (-r[0], -r[1].votes.net, r[1].path))
        ranked = ranked[: max(1, limit)]

        paths = [doc.path for _, doc, _ in ranked]
        snippets = _snippets(conn, parsed, paths)
        sections = _sections(conn, parsed, {p: candidates[p].section_id for p in paths})

    hits: list[SearchHit] = []
    for score, doc, reason in ranked:
        hint = candidates[doc.path].hint
        snippet = snippets.get(doc.path) or doc.summary or _shorten(doc.body)
        section = sections.get(doc.path)
        hits.append(
            SearchHit(
                path=doc.path,
                title=doc.title,
                summary=doc.summary,
                snippet=f"{hint}. {doc.summary}".strip() if hint else snippet,
                score=score,
                scope=doc.scope,
                match_reason="graph_1hop" if hint and hint.startswith("Linked") else reason,
                tags=doc.tags,
                votes=doc.votes,
                needs_review=doc.votes.needs_review,
                disputed=doc.votes.disputed,
                relation_count=docs[doc.path][1],
                origin_repo=doc.origin.repo if doc.origin else None,
                section_breadcrumb=section["breadcrumb"] if section else None,
                section_lines=(section["start_line"], section["end_line"]) if section else None,
                superseded_by=replacements.get(doc.path),
                inactive=inactive_reason(doc),
                updated_at=doc.updated_at,
                verified_at=doc.verified_at,
            )
        )
    return hits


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
    for hit in search(index, query, cwd=cwd, limit=limit + 4, include_all_projects=True):
        found = words(hit.title, hit.summary, *hit.tags)
        overlap = len(wanted & found) / len(wanted | found)
        same_title = hit.title.strip().lower() == title.strip().lower()
        if hit.path != exclude_path and (overlap >= 0.45 or same_title):
            similar.append(hit)
    return similar[:limit]
