"""SQLite index derived from the vault: keyword search tables, sections, links and embeddings."""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any

from kovara import schema, vote_state
from kovara.chunks import contextual_text, split_note
from kovara.config import KovaraConfig
from kovara.embeddings import EmbeddingProvider, build_embedding_provider, pack_vector
from kovara.ledger import ledger_stamp, read_ledger
from kovara.lifecycle import inactive_reason, outdated_notes, parse_time
from kovara.links import NoteNames
from kovara.markdown import FOLDER_NOTE, body_hash, normalize_dir_path, normalize_doc_path, time_of
from kovara.models import (
    KnowledgeDoc,
    Origin,
    RelationEdgeInfo,
    Scope,
    SearchHit,
    Votes,
    WorkspaceIdentity,
)
from kovara.query import identifier_words
from kovara.reranking import Reranker, build_reranker
from kovara.usage import UsageLog
from kovara.vault import DocNotFoundError, Vault
from kovara.vote_state import VoteLedger, judge, remaining_weight
from kovara.workspace import doc_matches_workspace

_IMPLICIT_EMBED_SECONDS = 5.0
_EMBED_BATCH = 32


def _scope_key(doc: KnowledgeDoc) -> str | None:
    """Notes with the same key are visible in the same workspaces (None: in every one)."""
    if doc.scope == "global":
        return None
    origin = doc.origin or Origin()
    return json.dumps([origin.repo, origin.root_commit, origin.path, doc.applies_to])


# For lists of any length; SQLite limits how many "?" one statement can have
AMONG = "IN (SELECT value FROM json_each(?))"


def among(values: Iterable[object]) -> str:
    """The parameter that goes with ``AMONG``."""
    return json.dumps(list(values))


def _content_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _use_wal(conn: sqlite3.Connection, seconds: float = 5.0) -> None:
    """Switch to WAL. If others use the database, SQLite may refuse at once instead of waiting."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.02)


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
        *,
        reranker: Reranker | None = None,
        now: Callable[[], datetime] | None = None,
        usage: UsageLog | None = None,
        extra_fts_text: Callable[[KnowledgeDoc], str] | None = None,
    ) -> None:
        self.vault = vault
        self.config = config or vault.config
        self.db_path = self.config.db_path
        self.embedder = embedder or build_embedding_provider(self.config.embeddings)
        self.reranker = reranker if reranker is not None else build_reranker(self.config.reranker)
        self._now_fn = now if now is not None else getattr(vault, "_now_fn", None)
        self.usage = usage if usage is not None else UsageLog(self.config, now=self._now_fn)
        self.extra_fts_text = extra_fts_text
        self._init_db()

    def _clock_now(self) -> datetime | None:
        if self._now_fn is None:
            return None
        dt = self._now_fn()
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)

    @contextlib.contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        self.config.ensure_dirs()
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA synchronous=NORMAL")
            yield conn
        finally:
            conn.close()

    @contextlib.contextmanager
    def connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        """One transaction, so all queries see the same notes even if others write meanwhile."""
        with self._open() as conn:
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield conn
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            if conn.in_transaction:
                conn.execute("COMMIT")

    def _init_db(self) -> None:
        """Create or upgrade the schema in one transaction (WAL persists in the DB file)."""
        with self._open() as conn:
            if self._schema_is_current(conn):
                return
            _use_wal(conn)

        with self.connection(write=True) as conn:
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
        conn.execute("DELETE FROM doc_tags WHERE path = ?", (path,))
        conn.execute("DELETE FROM docs WHERE path = ?", (path,))

    def _upsert_doc(
        self,
        conn: sqlite3.Connection,
        doc: KnowledgeDoc,
        mtime_ns: int,
        file_size: int,
        names: NoteNames,
    ) -> str:
        content_hash = _content_hash(doc.raw)

        # Collect deduplicated edges (frontmatter + inline wikilinks)
        edge_rows: list[tuple[str, str, str, str, str | None, str]] = []
        seen_edges: set[tuple[str, str]] = set()
        explicit_targets: set[str] = set()
        for rel in doc.relations:
            target = names.resolve(rel.target)
            explicit_targets.add(target)
            key = (target, rel.type)
            if key not in seen_edges:
                seen_edges.add(key)
                edge_rows.append(
                    (doc.path, target, rel.target, rel.type, rel.note, "frontmatter")
                )
        for target_raw in doc.inline_links:
            target = names.resolve(target_raw)
            if target in explicit_targets or target == doc.path:
                continue
            key = (target, "wikilink")
            if key not in seen_edges:
                seen_edges.add(key)
                edge_rows.append((doc.path, target, target_raw, "wikilink", None, "inline"))

        rel_count = len({e[1] for e in edge_rows})

        self._delete_doc_rows(conn, doc.path)
        cur = conn.execute(
            """
            INSERT INTO docs (
                path, note_id, title, summary, kind, scope, pinned, status, valid_from, valid_until, tags_json,
                aliases_json, origin_repo, origin_commit, origin_path, applies_to_json, scope_key,
                votes_up, votes_down, votes_resolved, relation_count,
                updated_at, verified_at, occurred_at, extra_json,
                mtime_ns, file_size, content_hash, body_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc.path,
                doc.id,
                doc.title,
                doc.summary,
                doc.kind,
                doc.scope,
                1 if doc.pinned else 0,
                doc.status,
                doc.valid_from,
                doc.valid_until,
                json.dumps(doc.tags),
                json.dumps(doc.aliases),
                doc.origin.repo if doc.origin else None,
                doc.origin.root_commit if doc.origin else None,
                doc.origin.path if doc.origin else None,
                json.dumps(doc.applies_to),
                _scope_key(doc),
                doc.votes.up,
                doc.votes.down,
                doc.votes.resolved,
                rel_count,
                doc.updated_at,
                doc.verified_at,
                doc.occurred_at,
                json.dumps(doc.extra_frontmatter, default=str),
                mtime_ns,
                file_size,
                content_hash,
                body_hash(doc.body),
            ),
        )
        doc_rowid = cur.lastrowid
        tags_text = " ".join(doc.tags)
        if self.extra_fts_text is not None:
            extra_text = (self.extra_fts_text(doc) or "").strip()
            if extra_text:
                tags_text = f"{tags_text} {extra_text}".strip()
        conn.execute(
            "INSERT INTO docs_fts (rowid, path, title, aliases, summary, tags, body, identifiers) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                doc_rowid,
                doc.path,
                doc.title,
                "\n".join(doc.aliases),
                doc.summary,
                tags_text,
                doc.body,
                identifier_words("\n".join((doc.title, *doc.aliases, doc.summary, *doc.tags, doc.body))),
            ),
        )
        conn.executemany(
            "INSERT OR IGNORE INTO doc_tags (tag, path) VALUES (?, ?)",
            [(t.lower(), doc.path) for t in doc.tags],
        )

        if edge_rows:
            conn.executemany(
                "INSERT INTO doc_edges (source, target, written_target, type, note, origin_kind) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                edge_rows,
            )

        for sec in split_note(doc):
            text = contextual_text(
                path=doc.path,
                title=doc.title,
                aliases=doc.aliases,
                summary=doc.summary,
                tags=doc.tags,
                breadcrumb=sec.breadcrumb,
                body=sec.body,
            )
            scur = conn.execute(
                """
                INSERT INTO doc_sections
                    (path, heading, breadcrumb, level, start_line, end_line, text_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc.path,
                    sec.heading,
                    sec.breadcrumb,
                    sec.level,
                    sec.start_line,
                    sec.end_line,
                    _content_hash(text),
                ),
            )
            conn.execute(
                "INSERT INTO sections_fts (rowid, path, breadcrumb, body, identifiers) "
                "VALUES (?, ?, ?, ?, ?)",
                (scur.lastrowid, doc.path, sec.breadcrumb, sec.body, identifier_words(sec.body)),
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
        self.sync(embed_seconds=0)
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT d.* FROM docs d
                WHERE (d.scope = 'project' OR d.pinned = 1 OR d.origin_repo = ?)
                  AND d.path NOT IN (SELECT target FROM doc_edges WHERE type = 'supersedes')
                  AND d.status = 'active'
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
            doc = self.row_to_doc(row)
            eligible, reason = doc_matches_workspace(doc, workspace)
            if not eligible or inactive_reason(doc, as_of=self._clock_now()):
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

    def sync(
        self, *, force: bool = False, embed_seconds: float | None = _IMPLICIT_EMBED_SECONDS
    ) -> dict[str, int]:
        """Bring the index up to date with the Markdown files.

        Embedding a large vault can take minutes, so it stops after ``embed_seconds`` and continues
        on the next call (None: no limit, 0: skip). Until then keyword search covers the rest.
        """
        if not self.db_path.exists():
            self._init_db()
        stats = self._sync_docs(force=force)
        stats["embedded"] = 0
        if self.embedder.model_id != "none" and embed_seconds != 0:
            stats["embedded"] = self._sync_embeddings(embed_seconds)
            if stats["embedded"]:  # notes may have changed while the model was running
                self._sync_docs(force=False)
        return stats

    def _sync_docs(self, *, force: bool) -> dict[str, int]:
        disk_stats = self.vault.scan()
        stamp = ledger_stamp(self.config.votes_log_path)

        # Read-only snapshot: no write lock is needed when nothing changed
        with self.connection() as conn:
            existing = {
                r["path"]: (r["mtime_ns"], r["file_size"])
                for r in conn.execute("SELECT path, mtime_ns, file_size FROM docs")
            }
            known_votes = conn.execute("SELECT value FROM meta WHERE key = 'ledger'").fetchone()
        voted = known_votes is None or known_votes["value"] != stamp
        removed_paths = sorted(set(existing) - set(disk_stats))
        dirty_paths = [p for p, stat in disk_stats.items() if force or existing.get(p) != stat]
        if not force and not removed_paths and not dirty_paths and not voted:
            return {"total": len(disk_stats), "indexed": 0, "removed": 0}

        names = NoteNames(disk_stats)
        if set(existing) != set(disk_stats):
            dirty_paths = sorted(
                {*dirty_paths, *(self._with_moved_links(names) & disk_stats.keys())}
            )

        # Parse outside the write lock
        parsed: list[tuple[KnowledgeDoc, tuple[int, int]]] = []
        for p in dirty_paths:
            with contextlib.suppress(DocNotFoundError):
                parsed.append((self.vault.read(p), disk_stats[p]))

        ledger = VoteLedger(read_ledger(self.config.votes_log_path))

        with self.connection(write=True) as conn:
            if force:
                for table in schema.CONTENT_TABLES:
                    conn.execute(f"DELETE FROM {table}")
            if parsed:  # others may have added or removed link targets since the first scan
                names = NoteNames(self.vault.scan())
            for old_path in removed_paths:
                if not self.vault.exists(old_path):
                    self._delete_doc_rows(conn, old_path)
            for doc, stat in parsed:
                # Index what is on disk now, not what was parsed a moment ago
                current = self._stat(doc.path)
                if current is None:
                    self._delete_doc_rows(conn, doc.path)
                    continue
                fresh = doc if current == stat else self.vault.read(doc.path)
                self._upsert_doc(conn, fresh, *current, names)
            self._judge_votes(conn, ledger, None if voted or force else dirty_paths)
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('ledger', ?)", (stamp,)
            )
            conn.execute(
                "DELETE FROM embeddings WHERE text_hash NOT IN (SELECT text_hash FROM doc_sections)"
            )
        return {"total": len(disk_stats), "indexed": len(parsed), "removed": len(removed_paths)}

    def _judge_votes(
        self, conn: sqlite3.Connection, ledger: VoteLedger, paths: Iterable[str] | None
    ) -> None:
        """Store what the votes on the given notes (None: on all) mean."""
        rows = conn.execute(
            f"""
            SELECT * FROM docs
            WHERE (? OR path {AMONG})
              AND (votes_up + votes_down > 0 OR weighed_at IS NOT NULL
                   OR path {AMONG} OR note_id {AMONG})
            """,
            (paths is None, among(paths or ()), among(ledger.paths), among(ledger.note_ids)),
        ).fetchall()
        updates = []
        ref = self._clock_now()
        weighed_at = (ref if ref is not None else vote_state.now()).isoformat()
        for row in rows:
            doc = self.row_to_doc(row)
            verdict = judge(doc, row["body_hash"], ledger.of(doc.path, doc.id), at=ref)
            weights = (verdict.recent_up, verdict.recent_down)
            updates.append((verdict.review, *weights, weighed_at, doc.path))
        conn.executemany(
            "UPDATE docs SET review = ?, recent_up = ?, recent_down = ?, weighed_at = ? "
            "WHERE path = ?",
            updates,
        )

    def _with_moved_links(self, names: NoteNames) -> set[str]:
        """Unchanged notes whose short links lead elsewhere now that notes came or went."""
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT source, target, written_target FROM doc_edges "
                "WHERE instr(written_target, '/') = 0"
            ).fetchall()
        return {r["source"] for r in rows if names.resolve(r["written_target"]) != r["target"]}

    def _sync_embeddings(self, seconds: float | None) -> int:
        """Embed new or changed sections in batches, saving each one, outside the write lock."""
        model = self.embedder.model_id
        with self.connection() as conn:
            # Vectors of removed sections are deleted, so equal numbers mean that none is missing
            sections = conn.execute("SELECT COUNT(DISTINCT text_hash) FROM doc_sections")
            vectors = conn.execute("SELECT COUNT(*) FROM embeddings WHERE model = ?", (model,))
            if sections.fetchone()[0] == vectors.fetchone()[0]:
                return 0
            rows = conn.execute(
                """
                SELECT s.text_hash, s.path, s.breadcrumb, f.body, d.title, d.aliases_json,
                       d.summary, d.tags_json
                FROM doc_sections s
                JOIN sections_fts f ON f.rowid = s.id
                JOIN docs d ON d.path = s.path
                WHERE NOT EXISTS (
                    SELECT 1 FROM embeddings e WHERE e.text_hash = s.text_hash AND e.model = ?
                )
                GROUP BY s.text_hash
                """,
                (model,),
            ).fetchall()

        deadline = None if seconds is None else time.monotonic() + seconds
        done = 0
        for start in range(0, len(rows), _EMBED_BATCH):
            if deadline is not None and time.monotonic() >= deadline:
                break
            batch = rows[start : start + _EMBED_BATCH]
            texts = [
                contextual_text(
                    path=r["path"],
                    title=r["title"],
                    aliases=json.loads(r["aliases_json"]),
                    summary=r["summary"],
                    tags=json.loads(r["tags_json"]),
                    breadcrumb=r["breadcrumb"],
                    body=r["body"],
                )
                for r in batch
            ]
            vectors = self.embedder.embed_documents(texts)
            if not vectors or len(vectors) != len(batch):
                break
            with self.connection(write=True) as conn:
                conn.executemany(
                    "INSERT OR REPLACE INTO embeddings (text_hash, model, vector) VALUES (?, ?, ?)",
                    [
                        (r["text_hash"], model, pack_vector(v))
                        for r, v in zip(batch, vectors, strict=True)
                    ],
                )
            done += len(batch)
        return done

    def links_of(self, conn: sqlite3.Connection, paths: Iterable[str]) -> list[RelationEdgeInfo]:
        """All links from or to the given notes, in the order they were written."""
        rows = conn.execute(
            f"""
            SELECT e.*, t.title AS target_title, s.title AS source_title
            FROM doc_edges e
            LEFT JOIN docs t ON t.path = e.target
            LEFT JOIN docs s ON s.path = e.source
            WHERE e.source {AMONG} OR e.target {AMONG}
            ORDER BY e.source, e.rowid
            """,
            (among(paths),) * 2,
        )
        return [
            RelationEdgeInfo(
                source=r["source"],
                target=r["target"],
                type=r["type"],
                note=r["note"],
                origin_kind=r["origin_kind"],
                exists=r["target_title"] is not None,
                target_title=r["target_title"],
                source_title=r["source_title"],
            )
            for r in rows
        ]

    def get_indexed_edges(
        self, doc_path: str
    ) -> tuple[list[RelationEdgeInfo], list[RelationEdgeInfo]]:
        """Return (outgoing, incoming) links of one note."""
        path = normalize_doc_path(doc_path)
        self.sync(embed_seconds=0)
        with self.connection() as conn:
            links = self.links_of(conn, [path])
        return [e for e in links if e.source == path], [e for e in links if e.target == path]

    def list_notes(self, directory: str = "", scope: Scope | None = None) -> list[KnowledgeDoc]:
        """Metadata of all notes (no text, no links), without reading them from disk."""
        folder = normalize_dir_path(directory)
        self.sync(embed_seconds=0)
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM docs ORDER BY path").fetchall()
        return [
            self.row_to_doc(r)
            for r in rows
            if (not folder or r["path"].startswith(f"{folder}/")) and scope in (None, r["scope"])
        ]

    def folder_summaries(self, paths: Iterable[str]) -> dict[str, str]:
        """For the folders of these notes, the summary of the nearest ``_index.md`` above them."""
        parents = {str(p) for path in paths for p in PurePosixPath(path).parents if str(p) != "."}
        with self.connection() as conn:
            rows = conn.execute(
                f"SELECT path, summary FROM docs WHERE summary != '' AND status = 'active' AND path {AMONG}",
                (among([f"{folder}/{FOLDER_NOTE}" for folder in parents]),),
            ).fetchall()
        described = {r["path"].rsplit("/", 1)[0]: r["summary"] for r in rows}
        nearest = (
            next((str(p) for p in PurePosixPath(path).parents if str(p) in described), None)
            for path in paths
        )
        return {folder: described[folder] for folder in dict.fromkeys(nearest) if folder}

    def row_to_doc(self, row: sqlite3.Row) -> KnowledgeDoc:
        origin = None
        if row["origin_repo"] or row["origin_commit"] or row["origin_path"]:
            origin = Origin(
                repo=row["origin_repo"],
                root_commit=row["origin_commit"],
                path=row["origin_path"],
            )
        votes = Votes(
            up=row["votes_up"],
            down=row["votes_down"],
            resolved=row["votes_resolved"],
            review=row["review"],
        )
        if weighed_at := parse_time(row["weighed_at"]):
            left = remaining_weight(weighed_at, row["kind"], at=self._clock_now())
            votes.recent_up, votes.recent_down = row["recent_up"] * left, row["recent_down"] * left
        return KnowledgeDoc(
            path=row["path"],
            id=row["note_id"],
            title=row["title"],
            summary=row["summary"],
            kind=row["kind"],
            scope=row["scope"],
            pinned=bool(row["pinned"]),
            status=row["status"],
            valid_from=row["valid_from"],
            valid_until=row["valid_until"],
            tags=json.loads(row["tags_json"]),
            aliases=json.loads(row["aliases_json"]),
            origin=origin,
            applies_to=json.loads(row["applies_to_json"]),
            votes=votes,
            updated_at=row["updated_at"],
            verified_at=row["verified_at"],
            occurred_at=row["occurred_at"],
            extra_frontmatter=json.loads(row["extra_json"] or "{}"),
            modified_at=time_of(row["mtime_ns"]),
        )

    def outdated_among(self, paths: Iterable[str]) -> dict[str, str]:
        """Map those of ``paths`` that are no longer current to the reason."""
        wanted = list(paths)
        if not wanted:
            return {}
        with self.connection() as conn:
            docs = [
                self.row_to_doc(r)
                for r in conn.execute(f"SELECT * FROM docs WHERE path {AMONG}", (among(wanted),))
            ]
            edges = [
                tuple(r)
                for r in conn.execute(
                    "SELECT source, type, target FROM doc_edges "
                    "WHERE type IN ('supersedes', 'contradicts')"
                )
            ]
            known = {r[0] for r in conn.execute("SELECT path FROM docs")}
        return outdated_notes(docs, edges, known.__contains__, as_of=self._clock_now())

    def search(self, query: str, **filters: Any) -> list[SearchHit]:
        """Return the notes that best answer ``query``; see :func:`kovara.search.search`."""
        from kovara.search import search

        return search(self, query, **filters)

    def find_similar(self, **note: Any) -> list[SearchHit]:
        """Find likely duplicates of a new note; see :func:`kovara.search.find_similar`."""
        from kovara.search import find_similar

        return find_similar(self, **note)

    def find_neighbours(self, **note: Any) -> list[SearchHit]:
        """Find the closest notes to a new one; see :func:`kovara.search.find_neighbours`."""
        from kovara.search import find_neighbours

        return find_neighbours(self, **note)
