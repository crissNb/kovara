"""SQLite FTS5 search index with workspace scoping, vote weighting, and optional hybrid RRF."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from kovara.config import KovaraConfig
from kovara.embeddings import (
    EmbeddingProvider,
    build_embedding_provider,
    cosine_similarity,
    pack_vector,
    unpack_vector,
)
from kovara.markdown import normalize_dir_path
from kovara.models import KnowledgeDoc, Origin, Scope, SearchHit, Votes, WorkspaceIdentity
from kovara.vault import Vault
from kovara.workspace import detect_workspace, doc_matches_workspace, workspace_stack_overlap

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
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


class SearchIndex:
    """Rebuildable local SQLite FTS5 + optional vector index over the Markdown vault."""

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

    def _connect(self) -> sqlite3.Connection:
        self.config.ensure_dirs()
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS docs (
                    path TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    origin_repo TEXT,
                    origin_commit TEXT,
                    origin_path TEXT,
                    applies_to_json TEXT NOT NULL,
                    votes_up INTEGER NOT NULL DEFAULT 0,
                    votes_down INTEGER NOT NULL DEFAULT 0,
                    relation_count INTEGER NOT NULL DEFAULT 0,
                    mtime_ns INTEGER NOT NULL,
                    content_hash TEXT NOT NULL,
                    body TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
                    path,
                    title,
                    summary,
                    tags,
                    body,
                    tokenize='porter unicode61'
                );

                CREATE TABLE IF NOT EXISTS doc_embeddings (
                    path TEXT PRIMARY KEY,
                    model TEXT NOT NULL,
                    dim INTEGER NOT NULL,
                    vector BLOB NOT NULL,
                    content_hash TEXT NOT NULL
                );
                """
            )

    def _doc_embedding_text(self, doc: KnowledgeDoc) -> str:
        parts = [doc.title, doc.path]
        if doc.summary:
            parts.append(doc.summary)
        if doc.tags:
            parts.append(" ".join(doc.tags))
        parts.append(doc.body[:4000])
        return "\n".join(parts)

    def _upsert_doc(self, conn: sqlite3.Connection, doc: KnowledgeDoc, mtime_ns: int) -> str:
        content_hash = hashlib.sha256(doc.raw.encode("utf-8")).hexdigest()[:24]
        rel_targets = {r.target for r in doc.relations} | set(doc.inline_links)
        conn.execute(
            """
            INSERT INTO docs (
                path, title, summary, scope, tags_json,
                origin_repo, origin_commit, origin_path, applies_to_json,
                votes_up, votes_down, relation_count, mtime_ns, content_hash, body
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(path) DO UPDATE SET
                title=excluded.title,
                summary=excluded.summary,
                scope=excluded.scope,
                tags_json=excluded.tags_json,
                origin_repo=excluded.origin_repo,
                origin_commit=excluded.origin_commit,
                origin_path=excluded.origin_path,
                applies_to_json=excluded.applies_to_json,
                votes_up=excluded.votes_up,
                votes_down=excluded.votes_down,
                relation_count=excluded.relation_count,
                mtime_ns=excluded.mtime_ns,
                content_hash=excluded.content_hash,
                body=excluded.body
            """,
            (
                doc.path,
                doc.title,
                doc.summary,
                doc.scope,
                json.dumps(doc.tags),
                doc.origin.repo if doc.origin else None,
                doc.origin.root_commit if doc.origin else None,
                doc.origin.path if doc.origin else None,
                json.dumps(doc.applies_to),
                doc.votes.up,
                doc.votes.down,
                len(rel_targets),
                mtime_ns,
                content_hash,
                doc.body,
            ),
        )
        conn.execute("DELETE FROM docs_fts WHERE path = ?", (doc.path,))
        conn.execute(
            "INSERT INTO docs_fts (path, title, summary, tags, body) VALUES (?, ?, ?, ?, ?)",
            (doc.path, doc.title, doc.summary, " ".join(doc.tags), doc.body),
        )
        return content_hash

    def sync(self, *, force: bool = False) -> dict[str, int]:
        """Incrementally sync the SQLite index with canonical Markdown files on disk."""
        disk_paths = self.vault.iter_doc_paths()
        disk_set = set(disk_paths)
        indexed = 0
        removed = 0
        embedded = 0

        docs_needing_embed: list[tuple[KnowledgeDoc, str]] = []

        with self._connect() as conn:
            if force:
                conn.execute("DELETE FROM docs")
                conn.execute("DELETE FROM docs_fts")
                conn.execute("DELETE FROM doc_embeddings")

            existing = {
                row["path"]: (row["mtime_ns"], row["content_hash"])
                for row in conn.execute("SELECT path, mtime_ns, content_hash FROM docs")
            }

            # Remove deleted docs
            for old_path in set(existing) - disk_set:
                conn.execute("DELETE FROM docs WHERE path = ?", (old_path,))
                conn.execute("DELETE FROM docs_fts WHERE path = ?", (old_path,))
                conn.execute("DELETE FROM doc_embeddings WHERE path = ?", (old_path,))
                removed += 1

            emb_meta = {
                row["path"]: (row["model"], row["content_hash"])
                for row in conn.execute("SELECT path, model, content_hash FROM doc_embeddings")
            }

            for rel_path in disk_paths:
                fs_path = self.vault.resolve_fs_path(rel_path)
                mtime_ns = fs_path.stat().st_mtime_ns
                prev = existing.get(rel_path)
                if force or prev is None or prev[0] != mtime_ns:
                    doc = self.vault.read(rel_path)
                    chash = self._upsert_doc(conn, doc, mtime_ns)
                    indexed += 1
                    if self.embedder.model_id != "none":
                        docs_needing_embed.append((doc, chash))
                elif self.embedder.model_id != "none":
                    prev_emb = emb_meta.get(rel_path)
                    if prev_emb != (self.embedder.model_id, prev[1]):
                        doc = self.vault.read(rel_path)
                        docs_needing_embed.append((doc, prev[1]))

            if docs_needing_embed and self.embedder.model_id != "none":
                texts = [self._doc_embedding_text(d) for d, _ in docs_needing_embed]
                vectors = self.embedder.embed_texts(texts)
                if vectors and len(vectors) == len(docs_needing_embed):
                    for (doc, chash), vec in zip(docs_needing_embed, vectors, strict=True):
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
                            (
                                doc.path,
                                self.embedder.model_id,
                                len(vec),
                                pack_vector(vec),
                                chash,
                            ),
                        )
                        embedded += 1

        return {"total": len(disk_paths), "indexed": indexed, "removed": removed, "embedded": embedded}

    def _build_fts_queries(self, raw_query: str) -> list[str]:
        tokens = [t.lower() for t in _TOKEN_RE.findall(raw_query)]
        if not tokens:
            return []
        meaningful = [t for t in tokens if t not in _STOPWORDS] or tokens
        # Deduplicate while preserving order
        unique = list(dict.fromkeys(meaningful))
        quoted_prefix = [f'"{tok}"*' for tok in unique]

        queries: list[str] = []
        if len(quoted_prefix) == 1:
            queries.append(quoted_prefix[0])
        else:
            # Strict AND first, then relaxed OR so multi-word natural queries still recall well
            queries.append(" AND ".join(quoted_prefix))
            queries.append(" OR ".join(quoted_prefix))
        return queries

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
            tags=json.loads(row["tags_json"]),
            origin=origin,
            applies_to=json.loads(row["applies_to_json"]),
            votes=Votes(up=row["votes_up"], down=row["votes_down"]),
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
        """Search the vault with FTS5 BM25, optional vector RRF, workspace scoping, and voting."""
        self.sync(force=False)
        ws = workspace or (detect_workspace(cwd) if cwd is not None else None)
        norm_dir = normalize_dir_path(directory)
        tag_lower = tag.strip().lower() if tag else None

        fts_queries = self._build_fts_queries(query)
        fts_candidates: dict[str, tuple[float, str, sqlite3.Row]] = {}

        with self._connect() as conn:
            # 1. FTS5 BM25 candidates
            if fts_queries:
                for q_idx, fts_q in enumerate(fts_queries):
                    rows = conn.execute(
                        """
                        SELECT
                            d.*,
                            bm25(docs_fts, 3.0, 6.0, 3.5, 4.0, 1.0) AS rank_score,
                            snippet(docs_fts, 4, '[', ']', '...', 22) AS snip
                        FROM docs_fts
                        JOIN docs d ON d.path = docs_fts.path
                        WHERE docs_fts MATCH ?
                        ORDER BY rank_score ASC
                        LIMIT 100
                        """,
                        (fts_q,),
                    ).fetchall()
                    for row in rows:
                        path = row["path"]
                        # bm25() returns negative scores (more negative = better match)
                        raw_bm25 = abs(float(row["rank_score"]))
                        # Give strict AND matches a stronger base score than fallback OR matches
                        and_bonus = 1.25 if q_idx == 0 and len(fts_queries) > 1 else 1.0
                        lex_score = (raw_bm25 / (1.0 + raw_bm25) + 0.15) * and_bonus
                        if path not in fts_candidates or lex_score > fts_candidates[path][0]:
                            fts_candidates[path] = (lex_score, row["snip"] or "", row)
                    if len(fts_candidates) >= limit * 3 and q_idx == 0:
                        break
            else:
                # Empty query: return top docs by votes & recency within filters
                rows = conn.execute("SELECT * FROM docs ORDER BY path ASC LIMIT 200").fetchall()
                for row in rows:
                    fts_candidates[row["path"]] = (0.5, "", row)

            # 2. Optional vector semantic candidates (hybrid mode)
            vec_scores: dict[str, float] = {}
            all_rows_by_path: dict[str, sqlite3.Row] = {p: t[2] for p, t in fts_candidates.items()}
            use_vectors = (
                mode != "fts"
                and self.embedder.model_id != "none"
                and bool(query.strip())
            )
            if use_vectors:
                q_vecs = self.embedder.embed_texts([query])
                if q_vecs and q_vecs[0]:
                    q_vec = q_vecs[0]
                    emb_rows = conn.execute(
                        "SELECT path, vector FROM doc_embeddings WHERE model = ?",
                        (self.embedder.model_id,),
                    ).fetchall()
                    for erow in emb_rows:
                        sim = cosine_similarity(q_vec, unpack_vector(erow["vector"]))
                        if sim > 0.15:
                            vec_scores[erow["path"]] = sim
                    missing = [p for p in vec_scores if p not in all_rows_by_path]
                    if missing:
                        placeholders = ",".join("?" for _ in missing)
                        extra_rows = conn.execute(
                            f"SELECT * FROM docs WHERE path IN ({placeholders})",
                            missing,
                        ).fetchall()
                        for r in extra_rows:
                            all_rows_by_path[r["path"]] = r

        # Build ranks for RRF when vectors are active
        fts_ranked = sorted(fts_candidates.items(), key=lambda item: item[1][0], reverse=True)
        fts_rank_map = {path: idx + 1 for idx, (path, _) in enumerate(fts_ranked)}
        vec_ranked = sorted(vec_scores.items(), key=lambda item: item[1], reverse=True)
        vec_rank_map = {path: idx + 1 for idx, (path, _) in enumerate(vec_ranked)}

        candidate_paths = set(fts_candidates) | set(vec_scores)
        hits: list[SearchHit] = []

        k = self.config.embeddings.rrf_k
        w_vec = self.config.embeddings.vector_weight

        for path in candidate_paths:
            row = all_rows_by_path.get(path)
            if row is None:
                continue

            # Directory filter
            if norm_dir and not (path.startswith(f"{norm_dir}/") or path == f"{norm_dir}.md"):
                continue

            doc = self._row_to_doc_stub(row)

            # Explicit scope filter
            if scope_filter is not None and doc.scope != scope_filter:
                continue

            # Tag filter
            if tag_lower and tag_lower not in {t.lower() for t in doc.tags}:
                continue

            # Workspace scoping filter
            eligible, match_reason = doc_matches_workspace(doc, ws)
            if not eligible and not include_all_projects:
                continue
            if not eligible and include_all_projects:
                match_reason = "other_project_included"

            # Base relevance score
            if vec_scores:
                r_fts = fts_rank_map.get(path)
                r_vec = vec_rank_map.get(path)
                rrf = 0.0
                if r_fts is not None:
                    rrf += (1.0 - w_vec) / (k + r_fts)
                if r_vec is not None:
                    rrf += w_vec / (k + r_vec)
                # Normalize RRF into a human-friendly 0..1 scale
                base_score = rrf * (k + 1)
            else:
                base_score = fts_candidates[path][0]

            # Workspace contextual boost
            scope_boost = 1.0
            if match_reason.startswith("project_"):
                scope_boost = 1.18
            elif match_reason == "global_same_origin":
                scope_boost = 1.06
            elif match_reason == "other_project_included":
                scope_boost = 0.85

            # Light cross-repo stack affinity boost for global notes
            if doc.scope == "global" and ws is not None:
                overlap = workspace_stack_overlap(doc, ws)
                if overlap > 0:
                    scope_boost *= 1.0 + min(0.12, 0.04 * overlap)

            # Bayesian-dampened vote multiplier
            final_score = round(base_score * scope_boost * doc.votes.quality_multiplier, 4)

            raw_snip = fts_candidates[path][1] if path in fts_candidates else ""
            snippet = raw_snip.strip() or self._fallback_snippet(doc.summary, doc.body)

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
                    relation_count=int(row["relation_count"]),
                    origin_repo=doc.origin.repo if doc.origin else None,
                )
            )

        hits.sort(key=lambda h: (h.score, h.votes.net, h.path), reverse=True)
        return hits[: max(1, limit)]
