# Work Packet 1A — `ingest/store.py`
**Project:** Report Extractor & Analyser  
**Phase:** 1 — Evidence Store  
**Packet:** 1A of 3 (store.py only — do not touch any other module)

---

## Objective
Create the SQLite schema and all database access functions for the evidence store.
No parsing, no CLI, no file I/O beyond opening the SQLite database file.

---

## Files to create
```
ingest/__init__.py      ← empty, just makes ingest a package
ingest/store.py         ← all code for this packet goes here
```

Do not create any other files.

---

## Data types (define these in store.py; other modules will import from here)

```python
from dataclasses import dataclass, field
from typing import Optional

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
```

---

## Database schema (implement exactly this DDL in ensure_schema)

```sql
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
```

---

## Function signatures (implement all of these; no extra public functions)

```python
import sqlite3

def get_connection(db_path: str) -> sqlite3.Connection:
    """
    Open (or create) SQLite DB at db_path.
    Must enable: PRAGMA foreign_keys = ON
    Must enable: PRAGMA journal_mode = WAL
    """

def ensure_schema(conn: sqlite3.Connection) -> None:
    """
    Create tables and indexes if they don't exist.
    Must be idempotent — safe to call multiple times on the same DB.
    """

def doc_exists(conn: sqlite3.Connection, sha256: str) -> bool:
    """Return True if a document with this sha256 is already in the DB."""

def insert_document(conn: sqlite3.Connection, doc: DocumentRecord) -> int:
    """
    Insert doc into documents table.
    Commit immediately after insert.
    Return the new row's integer id.
    Raise on duplicate sha256 (let SQLite's UNIQUE constraint propagate).
    """

def insert_snippet(conn: sqlite3.Connection, snippet: SnippetRecord) -> None:
    """
    Insert one row into snippets.
    Do NOT commit — the caller (pipeline) batches all pages for a doc
    then calls commit() once.
    """

def commit(conn: sqlite3.Connection) -> None:
    """Explicit commit. Called by pipeline after bulk snippet inserts."""

def list_documents(conn: sqlite3.Connection) -> list[DocumentRecord]:
    """Return all rows from documents, ordered by id ASC."""

def get_snippets(conn: sqlite3.Connection, doc_id: int) -> list[SnippetRecord]:
    """Return all snippets for doc_id, ordered by page ASC."""
```

---

## Hard constraints
1. `store.py` is the **only** file in the project that writes SQL. No other module touches SQLite directly.
2. All functions accept a connection object — they never open their own connections.
3. `insert_document` commits; `insert_snippet` does not (design intent: one transaction per document, not per page).
4. Do not add any functions beyond those listed above.
5. No third-party libraries — stdlib `sqlite3` only.

---

## Acceptance tests
Run: `pytest tests/test_store.py -v`

The test file is provided separately and must not be modified.
All tests must pass. If a test fails, fix the implementation, not the test.

Place the test file at: `tests/test_store.py`
Place the conftest at: `tests/conftest.py`
(Both files provided separately by the architect.)

---

## Definition of done
`pytest tests/test_store.py` exits 0 with all tests passing.
Return a diff of `ingest/__init__.py` and `ingest/store.py` only.
