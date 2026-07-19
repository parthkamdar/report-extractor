from dataclasses import dataclass, field
from typing import Optional
import sqlite3

@dataclass
class DocumentRecord:
    sha256:      str
    path:        str
    filename:    str
    company:     Optional[str]
    quarter:     Optional[str]
    doc_type:    Optional[str]
    ingested_at: str            # ISO-8601 UTC string
    page_count:  int
    id:          Optional[int] = field(default=None)  # set after DB insert

@dataclass
class SnippetRecord:
    doc_id:     int
    page:       int             # 1-indexed
    text:       str             # never None; empty string if no text on page
    table_json: Optional[str]   # JSON-encoded list[table]; None if no tables
    id:         Optional[int] = field(default=None)

@dataclass
class PageContent:
    page:   int                           # 1-indexed
    text:   str
    tables: list[list[list[str]]]         # [table_i][row_j][col_k], all str


def get_connection(db_path: str) -> sqlite3.Connection:
    """
    Open (or create) SQLite DB at db_path.
    Must enable: PRAGMA foreign_keys = ON
    Must enable: PRAGMA journal_mode = WAL
    """
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def ensure_schema(conn: sqlite3.Connection) -> None:
    """
    Create tables and indexes if they don't exist.
    Must be idempotent — safe to call multiple times on the same DB.
    """
    ddl = """
    CREATE TABLE IF NOT EXISTS documents (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        sha256      TEXT    NOT NULL UNIQUE,
        path        TEXT    NOT NULL,
        filename    TEXT    NOT NULL,
        company     TEXT,
        quarter     TEXT,
        doc_type    TEXT    CHECK (doc_type IN ('earnings_release','annual_report','investor_deck')
                                  OR doc_type IS NULL),
        ingested_at TEXT    NOT NULL,
        page_count  INTEGER NOT NULL
    );

    CREATE TABLE IF NOT EXISTS snippets (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        doc_id      INTEGER NOT NULL REFERENCES documents(id),
        page        INTEGER NOT NULL,
        text        TEXT    NOT NULL,
        table_json  TEXT,
        UNIQUE (doc_id, page)
    );

    CREATE INDEX IF NOT EXISTS idx_snippets_doc  ON snippets(doc_id);
    CREATE INDEX IF NOT EXISTS idx_snippets_page ON snippets(doc_id, page);
    """
    conn.executescript(ddl)


def doc_exists(conn: sqlite3.Connection, sha256: str) -> bool:
    """Return True if a document with this sha256 is already in the DB."""
    cursor = conn.cursor()
    cursor.execute("SELECT 1 FROM documents WHERE sha256 = ? LIMIT 1", (sha256,))
    return cursor.fetchone() is not None


def insert_document(conn: sqlite3.Connection, doc: DocumentRecord) -> int:
    """
    Insert doc into documents table.
    Commit immediately after insert.
    Return the new row's integer id.
    Raise on duplicate sha256 (let SQLite's UNIQUE constraint propagate).
    """
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO documents (sha256, path, filename, company, quarter, doc_type, ingested_at, page_count)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (doc.sha256, doc.path, doc.filename, doc.company, doc.quarter, doc.doc_type, doc.ingested_at, doc.page_count)
    )
    doc.id = cursor.lastrowid
    conn.commit()
    return doc.id


def insert_snippet(conn: sqlite3.Connection, snippet: SnippetRecord) -> None:
    """
    Insert one row into snippets.
    Do NOT commit — the caller (pipeline) batches all pages for a doc
    then calls commit() once.
    """
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO snippets (doc_id, page, text, table_json)
        VALUES (?, ?, ?, ?)
        """,
        (snippet.doc_id, snippet.page, snippet.text, snippet.table_json)
    )
    snippet.id = cursor.lastrowid


def commit(conn: sqlite3.Connection) -> None:
    """Explicit commit. Called by pipeline after bulk snippet inserts."""
    conn.commit()


def list_documents(conn: sqlite3.Connection) -> list[DocumentRecord]:
    """Return all rows from documents, ordered by id ASC."""
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT sha256, path, filename, company, quarter, doc_type, ingested_at, page_count, id
        FROM documents
        ORDER BY id ASC
        """
    )
    rows = cursor.fetchall()
    return [
        DocumentRecord(
            sha256=row[0],
            path=row[1],
            filename=row[2],
            company=row[3],
            quarter=row[4],
            doc_type=row[5],
            ingested_at=row[6],
            page_count=row[7],
            id=row[8]
        )
        for row in rows
    ]


def get_snippets(conn: sqlite3.Connection, doc_id: int) -> list[SnippetRecord]:
    """Return all snippets for doc_id, ordered by page ASC."""
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT doc_id, page, text, table_json, id
        FROM snippets
        WHERE doc_id = ?
        ORDER BY page ASC
        """,
        (doc_id,)
    )
    rows = cursor.fetchall()
    return [
        SnippetRecord(
            doc_id=row[0],
            page=row[1],
            text=row[2],
            table_json=row[3],
            id=row[4]
        )
        for row in rows
    ]
