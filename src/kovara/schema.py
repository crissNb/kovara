"""SQLite schema for the rebuildable Kovara search index.

Statements stay separate because ``sqlite3.executescript()`` commits any open transaction
first, which would expose a half-built index to concurrent readers.
"""

from __future__ import annotations

SCHEMA_VERSION = "2"

# Everything here is derived from Markdown and is dropped when SCHEMA_VERSION changes.
DERIVED_TABLES = (
    "docs",
    "docs_fts",
    "doc_sections",
    "sections_fts",
    "doc_edges",
    "doc_embeddings",
)

SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS docs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        path TEXT UNIQUE NOT NULL,
        title TEXT NOT NULL,
        summary TEXT NOT NULL,
        scope TEXT NOT NULL,
        pinned INTEGER NOT NULL DEFAULT 0,
        tags_json TEXT NOT NULL,
        origin_repo TEXT,
        origin_commit TEXT,
        origin_path TEXT,
        applies_to_json TEXT NOT NULL,
        votes_up INTEGER NOT NULL DEFAULT 0,
        votes_down INTEGER NOT NULL DEFAULT 0,
        relation_count INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT,
        verified_at TEXT,
        mtime_ns INTEGER NOT NULL,
        file_size INTEGER NOT NULL DEFAULT 0,
        content_hash TEXT NOT NULL,
        body TEXT NOT NULL
    )
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
        path,
        title,
        summary,
        tags,
        body,
        tokenize='porter unicode61'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS doc_sections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        path TEXT NOT NULL,
        heading TEXT NOT NULL,
        breadcrumb TEXT NOT NULL,
        level INTEGER NOT NULL,
        start_line INTEGER NOT NULL,
        end_line INTEGER NOT NULL,
        body TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_doc_sections_path ON doc_sections(path)
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS sections_fts USING fts5(
        path UNINDEXED,
        breadcrumb,
        body,
        tokenize='porter unicode61'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS doc_edges (
        source TEXT NOT NULL,
        target TEXT NOT NULL,
        type TEXT NOT NULL,
        note TEXT,
        origin_kind TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_doc_edges_source ON doc_edges(source)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_doc_edges_target ON doc_edges(target)
    """,
    """
    CREATE TABLE IF NOT EXISTS doc_embeddings (
        path TEXT PRIMARY KEY,
        model TEXT NOT NULL,
        dim INTEGER NOT NULL,
        vector BLOB NOT NULL,
        content_hash TEXT NOT NULL
    )
    """,
)
