"""SQLite schema for the rebuildable Kovara search index.

Statements stay separate because ``sqlite3.executescript()`` commits any open transaction
first, which would expose a half-built index to concurrent readers.
"""

from __future__ import annotations

SCHEMA_VERSION = "9"

# Derived from Markdown and dropped when SCHEMA_VERSION changes. The "embeddings" table is keyed by
# the hash of the embedded text, so it stays valid and is kept.
CONTENT_TABLES = ("docs", "docs_fts", "doc_sections", "sections_fts", "doc_edges", "doc_tags")
DERIVED_TABLES = (*CONTENT_TABLES, "doc_embeddings")  # doc_embeddings: version 2 only

# The text of notes and sections is stored only in the FTS tables, under the same row id
SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS docs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        path TEXT UNIQUE NOT NULL,
        note_id TEXT,
        title TEXT NOT NULL,
        summary TEXT NOT NULL,
        kind TEXT,
        scope TEXT NOT NULL,
        pinned INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL,
        valid_from TEXT,
        valid_until TEXT,
        tags_json TEXT NOT NULL,
        aliases_json TEXT NOT NULL,
        origin_repo TEXT,
        origin_commit TEXT,
        origin_path TEXT,
        applies_to_json TEXT NOT NULL,
        scope_key TEXT,
        votes_up INTEGER NOT NULL DEFAULT 0,
        votes_down INTEGER NOT NULL DEFAULT 0,
        votes_resolved INTEGER NOT NULL DEFAULT 0,
        review TEXT NOT NULL DEFAULT '',  -- this and the weights: see vote_state.judge
        recent_up REAL NOT NULL DEFAULT 0,
        recent_down REAL NOT NULL DEFAULT 0,
        weighed_at TEXT,
        relation_count INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT,
        verified_at TEXT,
        occurred_at TEXT,
        extra_json TEXT NOT NULL DEFAULT '{}',
        mtime_ns INTEGER NOT NULL,
        file_size INTEGER NOT NULL DEFAULT 0,
        content_hash TEXT NOT NULL,
        body_hash TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_docs_occurred ON docs(occurred_at)
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
        path,
        title,
        aliases,
        summary,
        tags,
        body,
        identifiers,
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
        text_hash TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_doc_sections_path ON doc_sections(path)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_doc_sections_text_hash ON doc_sections(text_hash)
    """,
    """
    CREATE TABLE IF NOT EXISTS doc_tags (
        tag TEXT NOT NULL,
        path TEXT NOT NULL,
        PRIMARY KEY (tag, path)
    ) WITHOUT ROWID
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_doc_tags_path ON doc_tags(path)
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS sections_fts USING fts5(
        path UNINDEXED,
        breadcrumb,
        body,
        identifiers,
        tokenize='porter unicode61'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS doc_edges (
        source TEXT NOT NULL,
        target TEXT NOT NULL,
        written_target TEXT NOT NULL,  -- as in the note, before a short link is resolved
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
    # Not derived from the notes, so it is never dropped; see usage.py
    """
    CREATE TABLE IF NOT EXISTS doc_usage (
        day TEXT NOT NULL,
        path TEXT NOT NULL,
        found INTEGER NOT NULL DEFAULT 0,
        opened INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (day, path)
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE IF NOT EXISTS embeddings (
        text_hash TEXT NOT NULL,
        model TEXT NOT NULL,
        vector BLOB NOT NULL,
        PRIMARY KEY (text_hash, model)
    ) WITHOUT ROWID
    """,
)
