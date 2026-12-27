"""SQLite FTS5 search index with derived edges, heading sections, 1-hop graph boost, and RRF."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import re
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from kovara import schema
from kovara.config import KovaraConfig
from kovara.embeddings import (
    EmbeddingProvider,
    build_embedding_provider,
    cosine_similarity,
    pack_vector,
    unpack_vector,
)
from kovara.markdown import extract_sections, normalize_dir_path
from kovara.models import KnowledgeDoc, Origin, Scope, SearchHit, Votes, WorkspaceIdentity
from kovara.vault import DocNotFoundError, Vault
from kovara.workspace import detect_workspace, doc_matches_workspace, workspace_stack_overlap

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "do",
    "for",
    "from",
    "how",
    "i",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "that",
    "the",
    "this",
    "to",
    "what",
    "when",
    "where",
    "which",
    "with",
}
_GRAPH_BOOST_TYPES = {"depends_on", "part_of", "related", "wikilink"}


def _content_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _freshness_multiplier(
    pinned: bool,
    verified_at: str | None,
    updated_at: str | None,
    grace_days: int,
) -> float:
    """Gentle decay in [0.85, 1.0] after grace_days for unpinned notes; pinned stays 1.0."""
    if pinned:
        return 1.0
    anchor = _parse_iso(verified_at) or _parse_iso(updated_at)
    if anchor is None:
        return 1.0
    age_days = (datetime.now(UTC) - anchor).total_seconds() / 86400.0
    if age_days <= grace_days:
        return 1.0
    over = age_days - grace_days
    # Decay smoothly toward 0.85 over ~275 extra days
    factor = 0.85 + 0.15 * math.exp(-over / 180.0)
    return round(max(0.85, min(1.0, factor)), 4)


@dataclass(slots=True)
class VaultOverview:
    """Notes worth knowing about before a session starts, best first."""

    project: list[KnowledgeDoc] = field(default_factory=list)
    pinned: list[KnowledgeDoc] = field(default_factory=list)
    folders: list[tuple[str, int]] = field(default_factory=list)  # global notes only


class SearchIndex:
    """Rebuildable local SQLite FTS5 + derived graph/section + optional vector index."""

    def __init__(
        self,
        vault: Vault,
        config: KovaraConfig | None = None,
        embedder: EmbeddingProvider | None = None,
    ) -> None:
        self.vault = vault
        self.config = config or vault.config
        self.db_path = self.config.db_path
        self.embedder = embedder or build_embedding_provider(self.config.embeddings)
        self._init_db()

    @contextlib.contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        self.config.ensure_dirs()
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA synchronous=NORMAL")
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            if write and conn.in_transaction:
                conn.execute("COMMIT")
        except BaseException:
            if write and conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        """Create or upgrade the schema in one transaction (WAL persists in the DB file)."""
        with self._connection() as conn:
            if self._schema_is_current(conn):
                return
            conn.execute("PRAGMA journal_mode=WAL")

        with self._connection(write=True) as conn:
            if self._schema_is_current(conn):  # another process upgraded it meanwhile
                return
            conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
            for table in schema.DERIVED_TABLES:
                conn.execute(f"DROP TABLE IF EXISTS {table}")
            for statement in schema.SCHEMA_STATEMENTS:
                conn.execute(statement)
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)",
                (schema.SCHEMA_VERSION,),
            )

    @staticmethod
    def _schema_is_current(conn: sqlite3.Connection) -> bool:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'meta'").fetchone():
            return False
        row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        return row is not None and row["value"] == schema.SCHEMA_VERSION

    def _doc_embedding_text(self, doc: KnowledgeDoc) -> str:
        parts = [doc.title, doc.path]
        if doc.summary:
            parts.append(doc.summary)
        if doc.tags:
            parts.append(" ".join(doc.tags))
        parts.append(doc.body[:4000])
        return "\n".join(parts)

    def _resolve_inline_target(self, raw_target: str, stem_map: dict[str, list[str]]) -> str:
        if "/" in raw_target:
            return raw_target
        stem = raw_target.removesuffix(".md").lower().replace("_", "-")
        matches = stem_map.get(stem, [])
        return matches[0] if len(matches) == 1 else raw_target

    def _delete_doc_rows(self, conn: sqlite3.Connection, path: str) -> None:
        row = conn.execute("SELECT id FROM docs WHERE path = ?", (path,)).fetchone()
        if row is not None:
            conn.execute("DELETE FROM docs_fts WHERE rowid = ?", (row["id"],))
        sec_ids = [
            r["id"] for r in conn.execute("SELECT id FROM doc_sections WHERE path = ?", (path,))
        ]
        for sid in sec_ids:
            conn.execute("DELETE FROM sections_fts WHERE rowid = ?", (sid,))
        conn.execute("DELETE FROM doc_sections WHERE path = ?", (path,))
        conn.execute("DELETE FROM doc_edges WHERE source = ?", (path,))
        conn.execute("DELETE FROM docs WHERE path = ?", (path,))

    def _upsert_doc(
        self,
        conn: sqlite3.Connection,
        doc: KnowledgeDoc,
        mtime_ns: int,
        file_size: int,
        stem_map: dict[str, list[str]],
    ) -> str:
        content_hash = _content_hash(doc.raw)

        # Collect deduplicated edges (frontmatter + inline wikilinks)
        edge_rows: list[tuple[str, str, str, str | None, str]] = []
        seen_edges: set[tuple[str, str]] = set()
        explicit_targets: set[str] = set()
        for rel in doc.relations:
            target = self._resolve_inline_target(rel.target, stem_map)
            explicit_targets.add(target)
            key = (target, rel.type)
            if key not in seen_edges:
                seen_edges.add(key)
                edge_rows.append((doc.path, target, rel.type, rel.note, "frontmatter"))
        for target_raw in doc.inline_links:
            target = self._resolve_inline_target(target_raw, stem_map)
            if target in explicit_targets or target == doc.path:
                continue
            key = (target, "wikilink")
            if key not in seen_edges:
                seen_edges.add(key)
                edge_rows.append((doc.path, target, "wikilink", None, "inline"))

        rel_count = len({e[1] for e in edge_rows})

        self._delete_doc_rows(conn, doc.path)
        cur = conn.execute(
            """
            INSERT INTO docs (
                path, title, summary, scope, pinned, tags_json,
                origin_repo, origin_commit, origin_path, applies_to_json,
                votes_up, votes_down, relation_count,
                updated_at, verified_at, mtime_ns, file_size, content_hash, body
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc.path,
                doc.title,
                doc.summary,
                doc.scope,
                1 if doc.pinned else 0,
                json.dumps(doc.tags),
                doc.origin.repo if doc.origin else None,
                doc.origin.root_commit if doc.origin else None,
                doc.origin.path if doc.origin else None,
                json.dumps(doc.applies_to),
                doc.votes.up,
                doc.votes.down,
                rel_count,
                doc.updated_at,
                doc.verified_at,
                mtime_ns,
                file_size,
                content_hash,
                doc.body,
            ),
        )
        doc_rowid = cur.lastrowid
        conn.execute(
            "INSERT INTO docs_fts (rowid, path, title, summary, tags, body) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (doc_rowid, doc.path, doc.title, doc.summary, " ".join(doc.tags), doc.body),
        )

        if edge_rows:
            conn.executemany(
                "INSERT INTO doc_edges (source, target, type, note, origin_kind) "
                "VALUES (?, ?, ?, ?, ?)",
                edge_rows,
            )

        for sec in extract_sections(doc.raw, fallback_title=doc.title):
            scur = conn.execute(
                """
                INSERT INTO doc_sections (path, heading, breadcrumb, level, start_line, end_line, body)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc.path,
                    sec.heading,
                    sec.breadcrumb,
                    sec.level,
                    sec.start_line,
                    sec.end_line,
                    sec.body,
                ),
            )
            conn.execute(
                "INSERT INTO sections_fts (rowid, path, breadcrumb, body) VALUES (?, ?, ?, ?)",
                (scur.lastrowid, doc.path, sec.breadcrumb, sec.body),
            )

        return content_hash

    def _stat(self, rel_path: str) -> tuple[int, int] | None:
        try:
            st = self.vault.resolve_fs_path(rel_path).stat()
        except FileNotFoundError:
            return None
        return st.st_mtime_ns, st.st_size

    def overview(self, workspace: WorkspaceIdentity | None) -> VaultOverview:
        """Summarize the notes in scope using SQLite only (no embedding model, no bodies)."""
        self.sync(embed=False)
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT d.*, '' AS body FROM docs d
                WHERE (d.scope = 'project' OR d.pinned = 1 OR d.origin_repo = ?)
                  AND d.path NOT IN (SELECT target FROM doc_edges WHERE type = 'supersedes')
                """,
                (workspace.repo if workspace else None,),
            ).fetchall()
            folders = conn.execute(
                """
                SELECT CASE WHEN instr(path, '/') THEN substr(path, 1, instr(path, '/') - 1)
                            ELSE '(top level)' END AS folder,
                       COUNT(*) AS notes
                FROM docs WHERE scope = 'global' GROUP BY folder ORDER BY notes DESC, folder
                """
            ).fetchall()

        result = VaultOverview(folders=[(r["folder"], r["notes"]) for r in folders])
        for row in rows:
            doc = self._row_to_doc_stub(row)
            eligible, reason = doc_matches_workspace(doc, workspace)
            if not eligible:
                continue
            if doc.scope == "project" or (reason == "global_same_origin" and not doc.pinned):
                result.project.append(doc)
            else:
                result.pinned.append(doc)

        def newest_first(doc: KnowledgeDoc) -> str:
            return doc.verified_at or doc.updated_at or ""

        def importance(doc: KnowledgeDoc) -> tuple[bool, bool, float]:
            return doc.scope == "project", doc.pinned, doc.votes.quality_multiplier

        for docs in (result.project, result.pinned):
            docs.sort(key=newest_first, reverse=True)
            docs.sort(key=importance, reverse=True)
        return result

    def sync(self, *, force: bool = False, embed: bool = True) -> dict[str, int]:
        """Incrementally sync SQLite index; computes embeddings outside SQLite write lock.

        With ``embed=False`` missing vectors are left for the next full sync.
        """
        if not self.db_path.exists():
            self._init_db()
        disk_stats = self.vault.scan()

        # Fast read-only snapshot to avoid acquiring any write lock when nothing changed
        with self._connection(write=False) as conn:
            existing = {
                r["path"]: (r["mtime_ns"], r["file_size"], r["content_hash"])
                for r in conn.execute("SELECT path, mtime_ns, file_size, content_hash FROM docs")
            }
            emb_meta = {
                r["path"]: (r["model"], r["content_hash"])
                for r in conn.execute("SELECT path, model, content_hash FROM doc_embeddings")
            }

        disk_set = set(disk_stats)
        removed_paths = sorted(set(existing) - disk_set)
        dirty_paths: list[str] = []
        for p, (mtime_ns, fsize) in disk_stats.items():
            prev = existing.get(p)
            if force or prev is None or prev[0] != mtime_ns or prev[1] != fsize:
                dirty_paths.append(p)

        # Build stem map for unambiguous inline wikilink resolution
        stem_map: dict[str, list[str]] = {}
        for p in disk_stats:
            stem = p.rsplit("/", 1)[-1].removesuffix(".md").lower().replace("_", "-")
            stem_map.setdefault(stem, []).append(p)

        # Read modified docs from disk outside write lock
        parsed_dirty: list[tuple[KnowledgeDoc, int, int, str]] = []
        for p in dirty_paths:
            try:
                doc = self.vault.read(p)
            except DocNotFoundError:
                continue
            mtime_ns, fsize = disk_stats[p]
            chash = _content_hash(doc.raw)
            parsed_dirty.append((doc, mtime_ns, fsize, chash))

        # Identify docs needing embeddings and compute vectors OUTSIDE SQLite write lock
        docs_for_embed: list[tuple[KnowledgeDoc, str]] = []
        if embed and self.embedder.model_id != "none":
            dirty_map = {d.path: (d, ch) for d, _, _, ch in parsed_dirty}
            for p in disk_stats:
                if p in dirty_map:
                    docs_for_embed.append(dirty_map[p])
                else:
                    prev = existing.get(p)
                    if prev and emb_meta.get(p) != (self.embedder.model_id, prev[2]):
                        try:
                            docs_for_embed.append((self.vault.read(p), prev[2]))
                        except DocNotFoundError:
                            continue

        computed_embeddings: list[tuple[str, str, bytes]] = []
        if docs_for_embed:
            texts = [self._doc_embedding_text(d) for d, _ in docs_for_embed]
            vectors = self.embedder.embed_texts(texts)
            if vectors and len(vectors) == len(docs_for_embed):
                for (doc, chash), vec in zip(docs_for_embed, vectors, strict=True):
                    computed_embeddings.append((doc.path, chash, pack_vector(vec)))

        if not force and not removed_paths and not parsed_dirty and not computed_embeddings:
            return {"total": len(disk_stats), "indexed": 0, "removed": 0, "embedded": 0}

        with self._connection(write=True) as conn:
            if force:
                for table in schema.DERIVED_TABLES:
                    conn.execute(f"DELETE FROM {table}")

            for old_path in removed_paths:
                if not self.vault.exists(old_path):
                    self._delete_doc_rows(conn, old_path)
                    conn.execute("DELETE FROM doc_embeddings WHERE path = ?", (old_path,))

            # Embedding can take seconds: index what is on disk now, not what was parsed then
            indexed_hashes: dict[str, str] = {}
            for doc, mtime_ns, fsize, chash in parsed_dirty:
                current = self._stat(doc.path)
                if current is None:
                    self._delete_doc_rows(conn, doc.path)
                    continue
                if current != (mtime_ns, fsize):
                    doc = self.vault.read(doc.path)
                    chash = _content_hash(doc.raw)
                self._upsert_doc(conn, doc, *current, stem_map)
                indexed_hashes[doc.path] = chash

            for path, chash, blob in computed_embeddings:
                if indexed_hashes.get(path, chash) != chash or not self.vault.exists(path):
                    continue
                dim = len(blob) // 4
                conn.execute(
                    """
                    INSERT INTO doc_embeddings (path, model, dim, vector, content_hash)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(path) DO UPDATE SET
                        model=excluded.model,
                        dim=excluded.dim,
                        vector=excluded.vector,
                        content_hash=excluded.content_hash
                    """,
                    (path, self.embedder.model_id, dim, blob, chash),
                )

        return {
            "total": len(disk_stats),
            "indexed": len(parsed_dirty),
            "removed": len(removed_paths),
            "embedded": len(computed_embeddings),
        }

    def get_indexed_edges(
        self,
        path: str,
    ) -> tuple[list[dict], list[dict]]:
        """Return (outgoing, incoming) edges for a doc from the derived SQLite edge table."""
        self.sync(force=False)
        with self._connection(write=False) as conn:
            out_rows = conn.execute(
                """
                SELECT e.*, td.title AS target_title, sd.title AS source_title,
                       (td.path IS NOT NULL) AS target_exists
                FROM doc_edges e
                LEFT JOIN docs td ON td.path = e.target
                LEFT JOIN docs sd ON sd.path = e.source
                WHERE e.source = ?
                """,
                (path,),
            ).fetchall()
            in_rows = conn.execute(
                """
                SELECT e.*, td.title AS target_title, sd.title AS source_title,
                       1 AS target_exists
                FROM doc_edges e
                LEFT JOIN docs td ON td.path = e.target
                LEFT JOIN docs sd ON sd.path = e.source
                WHERE e.target = ?
                """,
                (path,),
            ).fetchall()
        return [dict(r) for r in out_rows], [dict(r) for r in in_rows]

    def _build_fts_queries(self, raw_query: str) -> list[str]:
        tokens = [t.lower() for t in _TOKEN_RE.findall(raw_query)]
        if not tokens:
            return []
        meaningful = [t for t in tokens if t not in _STOPWORDS] or tokens
        unique = list(dict.fromkeys(meaningful))
        quoted_prefix = [f'"{tok}"*' for tok in unique]

        if len(quoted_prefix) == 1:
            return [quoted_prefix[0]]
        return [" AND ".join(quoted_prefix), " OR ".join(quoted_prefix)]

    def _row_to_doc_stub(self, row: sqlite3.Row) -> KnowledgeDoc:
        origin = None
        if row["origin_repo"] or row["origin_commit"] or row["origin_path"]:
            origin = Origin(
                repo=row["origin_repo"],
                root_commit=row["origin_commit"],
                path=row["origin_path"],
            )
        return KnowledgeDoc(
            path=row["path"],
            title=row["title"],
            summary=row["summary"],
            scope=row["scope"],
            pinned=bool(row["pinned"]),
            tags=json.loads(row["tags_json"]),
            origin=origin,
            applies_to=json.loads(row["applies_to_json"]),
            votes=Votes(up=row["votes_up"], down=row["votes_down"]),
            updated_at=row["updated_at"],
            verified_at=row["verified_at"],
            body=row["body"],
        )

    def _fallback_snippet(self, summary: str, body: str) -> str:
        if summary:
            return summary
        flat = " ".join(body.split())
        if len(flat) <= 180:
            return flat
        return flat[:177].rstrip() + "..."

    def search(
        self,
        query: str,
        *,
        cwd: str | Path | None = None,
        workspace: WorkspaceIdentity | None = None,
        limit: int = 8,
        include_all_projects: bool = False,
        directory: str = "",
        tag: str | None = None,
        scope_filter: Scope | None = None,
        mode: str = "auto",  # auto | fts | hybrid
    ) -> list[SearchHit]:
        """Search with SQL pre-filtering, FTS5 BM25, optional RRF, 1-hop graph boost, and decay."""
        self.sync(force=False)
        ws = workspace or (detect_workspace(cwd) if cwd is not None else None)
        norm_dir = normalize_dir_path(directory)
        tag_lower = tag.strip().lower() if tag else None

        # SQL-level filter predicates to prevent cross-project/directory LIMIT starvation
        where_clauses: list[str] = []
        where_params: list[object] = []
        if norm_dir:
            where_clauses.append("(d.path LIKE ? OR d.path = ?)")
            where_params.extend([f"{norm_dir}/%", f"{norm_dir}.md"])
        if scope_filter is not None:
            where_clauses.append("d.scope = ?")
            where_params.append(scope_filter)
        elif not include_all_projects and ws is None:
            where_clauses.append("d.scope = 'global'")

        extra_sql = (" AND " + " AND ".join(where_clauses)) if where_clauses else ""

        def _is_eligible(row: sqlite3.Row) -> tuple[bool, str, KnowledgeDoc]:
            doc = self._row_to_doc_stub(row)
            if tag_lower and tag_lower not in {t.lower() for t in doc.tags}:
                return False, "tag_mismatch", doc
            eligible, reason = doc_matches_workspace(doc, ws)
            if not eligible and not include_all_projects:
                return False, reason, doc
            if not eligible and include_all_projects:
                return True, "other_project_included", doc
            return True, reason, doc

        query_stripped = query.strip()
        fts_queries = self._build_fts_queries(query_stripped)
        fts_candidates: dict[str, tuple[float, str, sqlite3.Row]] = {}
        eligible_fts_paths: set[str] = set()
        section_matches: dict[str, tuple[str, tuple[int, int]]] = {}
        superseded_map: dict[str, str] = {}

        with self._connection(write=False) as conn:
            # Load supersession map (target -> superseding doc)
            for srow in conn.execute(
                "SELECT source, target FROM doc_edges WHERE type = 'supersedes'"
            ):
                superseded_map.setdefault(srow["target"], srow["source"])

            # 1. FTS5 BM25 candidates
            if fts_queries:
                for q_idx, fts_q in enumerate(fts_queries):
                    rows = conn.execute(
                        f"""
                        SELECT
                            d.*,
                            bm25(docs_fts, 3.0, 6.0, 3.5, 4.0, 1.0) AS rank_score,
                            snippet(docs_fts, 4, '[', ']', '...', 22) AS snip
                        FROM docs_fts
                        JOIN docs d ON d.id = docs_fts.rowid
                        WHERE docs_fts MATCH ? {extra_sql}
                        ORDER BY rank_score ASC
                        LIMIT 250
                        """,
                        (fts_q, *where_params),
                    ).fetchall()
                    for row in rows:
                        path = row["path"]
                        raw_bm25 = abs(float(row["rank_score"]))
                        and_bonus = 1.25 if q_idx == 0 and len(fts_queries) > 1 else 1.0
                        lex_score = (raw_bm25 / (1.0 + raw_bm25) + 0.15) * and_bonus
                        if path not in fts_candidates or lex_score > fts_candidates[path][0]:
                            fts_candidates[path] = (lex_score, row["snip"] or "", row)
                        ok, _, _ = _is_eligible(row)
                        if ok:
                            eligible_fts_paths.add(path)
                    # Only skip relaxed OR query if we have enough *eligible* hits
                    if len(eligible_fts_paths) >= limit * 2 and q_idx == 0:
                        break

                # Best matching heading section per document
                sec_q = fts_queries[-1]
                sec_rows = conn.execute(
                    """
                    SELECT s.path, s.breadcrumb, s.start_line, s.end_line,
                           bm25(sections_fts, 3.0, 1.0) AS srank
                    FROM sections_fts
                    JOIN doc_sections s ON s.id = sections_fts.rowid
                    WHERE sections_fts MATCH ?
                    ORDER BY srank ASC
                    LIMIT 120
                    """,
                    (sec_q,),
                ).fetchall()
                for srow in sec_rows:
                    sp = srow["path"]
                    if sp not in section_matches:
                        section_matches[sp] = (
                            srow["breadcrumb"],
                            (int(srow["start_line"]), int(srow["end_line"])),
                        )
            elif not query_stripped:
                # Truly empty query: list docs within SQL filters
                base_where = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
                rows = conn.execute(
                    f"SELECT d.* FROM docs d {base_where} ORDER BY d.path ASC LIMIT 500",
                    where_params,
                ).fetchall()
                for row in rows:
                    fts_candidates[row["path"]] = (0.5, "", row)

            # 2. Optional vector semantic candidates (top-50 + floor 0.32)
            vec_scores: dict[str, float] = {}
            all_rows_by_path: dict[str, sqlite3.Row] = {p: t[2] for p, t in fts_candidates.items()}
            use_vectors = (
                mode != "fts"
                and self.embedder.model_id != "none"
                and bool(query_stripped)
            )
            if use_vectors:
                q_vecs = self.embedder.embed_texts([query_stripped])
                if q_vecs and q_vecs[0]:
                    q_vec = q_vecs[0]
                    emb_rows = conn.execute(
                        "SELECT path, vector FROM doc_embeddings WHERE model = ?",
                        (self.embedder.model_id,),
                    ).fetchall()
                    scored_vecs: list[tuple[float, str]] = []
                    for erow in emb_rows:
                        sim = cosine_similarity(q_vec, unpack_vector(erow["vector"]))
                        if sim >= 0.32:
                            scored_vecs.append((sim, erow["path"]))
                    scored_vecs.sort(reverse=True)
                    if scored_vecs:
                        cutoff = max(0.32, scored_vecs[0][0] * 0.65)
                        for sim, p in scored_vecs[:50]:
                            if sim >= cutoff:
                                vec_scores[p] = sim
                    missing = [p for p in vec_scores if p not in all_rows_by_path]
                    if missing:
                        placeholders = ",".join("?" for _ in missing)
                        extra_rows = conn.execute(
                            f"SELECT * FROM docs WHERE path IN ({placeholders})",
                            missing,
                        ).fetchall()
                        for r in extra_rows:
                            all_rows_by_path[r["path"]] = r

            # Precompute RRF / base scores on seed candidates
            fts_ranked = sorted(fts_candidates.items(), key=lambda item: item[1][0], reverse=True)
            fts_rank_map = {path: idx + 1 for idx, (path, _) in enumerate(fts_ranked)}
            vec_ranked = sorted(vec_scores.items(), key=lambda item: item[1], reverse=True)
            vec_rank_map = {path: idx + 1 for idx, (path, _) in enumerate(vec_ranked)}

            k = self.config.embeddings.rrf_k
            w_vec = self.config.embeddings.vector_weight

            seed_scores: dict[str, tuple[float, str, KnowledgeDoc, sqlite3.Row]] = {}
            for path in set(fts_candidates) | set(vec_scores):
                row = all_rows_by_path.get(path)
                if row is None:
                    continue
                if norm_dir and not (path.startswith(f"{norm_dir}/") or path == f"{norm_dir}.md"):
                    continue
                if scope_filter is not None and row["scope"] != scope_filter:
                    continue
                ok, reason, doc = _is_eligible(row)
                if not ok:
                    continue

                if vec_scores:
                    r_fts = fts_rank_map.get(path)
                    r_vec = vec_rank_map.get(path)
                    rrf = 0.0
                    if r_fts is not None:
                        rrf += (1.0 - w_vec) / (k + r_fts)
                    if r_vec is not None:
                        rrf += w_vec / (k + r_vec)
                    base_score = rrf * (k + 1)
                else:
                    base_score = fts_candidates[path][0]

                seed_scores[path] = (base_score, reason, doc, row)

            # 3. 1-hop Mini-HippoRAG graph-associative expansion from top-5 seeds
            graph_boosts: dict[str, tuple[float, str]] = {}  # path -> (boost, hint_text)
            if query_stripped and seed_scores:
                top_seeds = sorted(
                    seed_scores.items(), key=lambda kv: kv[1][0], reverse=True
                )[:5]
                for seed_path, (seed_score, _, _, _) in top_seeds:
                    adj_edges = conn.execute(
                        """
                        SELECT source, target, type FROM doc_edges
                        WHERE (source = ? OR target = ?)
                          AND type IN ('depends_on', 'part_of', 'related', 'wikilink')
                        """,
                        (seed_path, seed_path),
                    ).fetchall()
                    deg = max(1, len(adj_edges))
                    prop = 0.35 * seed_score / math.sqrt(deg)
                    for e in adj_edges:
                        nbr = e["target"] if e["source"] == seed_path else e["source"]
                        if nbr == seed_path:
                            continue
                        hint = f"Linked via {e['type']} from {seed_path}"
                        prev_b = graph_boosts.get(nbr)
                        if prev_b is None or prop > prev_b[0]:
                            graph_boosts[nbr] = (prop, hint)

                # Fetch rows for 1-hop neighbors not already loaded
                new_nbrs = [p for p in graph_boosts if p not in all_rows_by_path]
                if new_nbrs:
                    placeholders = ",".join("?" for _ in new_nbrs)
                    for r in conn.execute(
                        f"SELECT * FROM docs WHERE path IN ({placeholders})", new_nbrs
                    ).fetchall():
                        all_rows_by_path[r["path"]] = r

        # Combine seeds + 1-hop graph neighbors and apply scope, vote, freshness & supersession
        hits: list[SearchHit] = []
        all_candidate_paths = set(seed_scores) | set(graph_boosts)

        for path in all_candidate_paths:
            if path in seed_scores:
                base_score, match_reason, doc, row = seed_scores[path]
                if path in graph_boosts:
                    base_score += graph_boosts[path][0] * 0.25
                graph_hint = None
            else:
                row = all_rows_by_path.get(path)
                if row is None:
                    continue
                if norm_dir and not (path.startswith(f"{norm_dir}/") or path == f"{norm_dir}.md"):
                    continue
                if scope_filter is not None and row["scope"] != scope_filter:
                    continue
                ok, _, doc = _is_eligible(row)
                if not ok:
                    continue
                base_score, graph_hint = graph_boosts[path]
                match_reason = "graph_1hop"

            scope_boost = 1.0
            if match_reason.startswith("project_"):
                scope_boost = 1.18
            elif match_reason == "global_same_origin":
                scope_boost = 1.06
            elif match_reason == "other_project_included":
                scope_boost = 0.85

            if doc.scope == "global" and ws is not None:
                overlap = workspace_stack_overlap(doc, ws)
                if overlap > 0:
                    scope_boost *= 1.0 + min(0.12, 0.04 * overlap)

            superseded_by = superseded_map.get(path)
            sup_mult = 0.55 if superseded_by else 1.0

            fresh_mult = _freshness_multiplier(
                doc.pinned,
                doc.verified_at,
                doc.updated_at,
                self.config.freshness.grace_days,
            )

            final_score = round(
                base_score * scope_boost * doc.votes.quality_multiplier * sup_mult * fresh_mult,
                4,
            )

            raw_snip = fts_candidates[path][1] if path in fts_candidates else ""
            # Only prefer FTS body snippet when it actually contains a highlighted match '[...]'
            if "[" in raw_snip and "]" in raw_snip:
                snippet = raw_snip.strip()
            elif graph_hint:
                snippet = f"{graph_hint}. {doc.summary}".strip() if doc.summary else graph_hint
            else:
                snippet = self._fallback_snippet(doc.summary, doc.body)

            sec_info = section_matches.get(path)
            hits.append(
                SearchHit(
                    path=doc.path,
                    title=doc.title,
                    summary=doc.summary,
                    snippet=snippet,
                    score=final_score,
                    scope=doc.scope,
                    match_reason=match_reason,
                    tags=doc.tags,
                    votes=doc.votes,
                    needs_review=doc.votes.needs_review,
                    disputed=doc.votes.disputed,
                    relation_count=int(row["relation_count"]),
                    origin_repo=doc.origin.repo if doc.origin else None,
                    section_breadcrumb=sec_info[0] if sec_info else None,
                    section_lines=sec_info[1] if sec_info else None,
                    superseded_by=superseded_by,
                )
            )

        hits.sort(key=lambda h: (h.score, h.votes.net, h.path), reverse=True)
        return hits[: max(1, limit)]

    def find_similar(
        self,
        *,
        title: str,
        summary: str = "",
        tags: list[str] | None = None,
        exclude_path: str | None = None,
        cwd: str | Path | None = None,
        limit: int = 3,
    ) -> list[SearchHit]:
        """Find potential near-duplicate notes before ingesting a new document."""
        query_parts = [title, summary, " ".join(tags or [])]
        query = " ".join(p for p in query_parts if p).strip()
        if not query:
            return []

        tokens = {
            t.lower()
            for t in _TOKEN_RE.findall(query)
            if len(t) >= 3 and t.lower() not in _STOPWORDS
        }
        if not tokens:
            return []

        hits = self.search(query, cwd=cwd, limit=limit + 4, include_all_projects=True)
        similar: list[SearchHit] = []
        for hit in hits:
            if exclude_path and hit.path == exclude_path:
                continue
            hit_tokens = {
                t.lower()
                for t in _TOKEN_RE.findall(f"{hit.title} {hit.summary} {' '.join(hit.tags)}")
                if len(t) >= 3 and t.lower() not in _STOPWORDS
            }
            if not hit_tokens:
                continue
            union = tokens | hit_tokens
            jaccard = len(tokens & hit_tokens) / len(union) if union else 0.0
            if jaccard >= 0.45 or hit.title.strip().lower() == title.strip().lower():
                similar.append(hit)
                if len(similar) >= limit:
                    break
        return similar
