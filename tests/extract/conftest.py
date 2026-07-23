"""tests/extract/conftest.py — ARCHITECT-OWNED. Read-only for agents.

Session-scoped real-corpus fixture for the verify-gate corpus tests: one
ingest of docs/ into a throwaway DB (same pattern as tests/retrieval, minus
embeddings — no index build is needed to test verification).
"""
import sqlite3
from pathlib import Path

import pytest

from ingest.pipeline import ingest_folder

DOCS_DIR = Path("docs")
AR_FILENAME = "AR-FY26.pdf"


@pytest.fixture(scope="session")
def corpus_db(tmp_path_factory):
    if not (DOCS_DIR / AR_FILENAME).exists():
        pytest.skip(f"{DOCS_DIR / AR_FILENAME} not present — corpus tests need the real docs/")
    db = tmp_path_factory.mktemp("extract_corpus") / "corpus.db"
    ingest_folder(str(DOCS_DIR), str(db))
    return db


@pytest.fixture(scope="session")
def ar_page(corpus_db):
    """ar_page(n) -> (text, table_json) for page n of the annual report."""
    con = sqlite3.connect(str(corpus_db))
    row = con.execute(
        "SELECT id FROM documents WHERE filename = ?", (AR_FILENAME,)
    ).fetchone()
    assert row is not None, f"{AR_FILENAME} not found in ingested documents"
    doc_id = row[0]

    def get(page: int):
        r = con.execute(
            "SELECT text, table_json FROM snippets WHERE doc_id = ? AND page = ?",
            (doc_id, page),
        ).fetchone()
        assert r is not None, f"AR page {page} missing from snippets"
        return r[0], r[1]

    return get
