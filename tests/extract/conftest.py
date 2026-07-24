"""tests/extract/conftest.py — ARCHITECT-OWNED. Read-only for agents. (v2:
adds corpus_page for ER access; ar_page retained unchanged.)

Session-scoped real-corpus fixture: one ingest of docs/ into a throwaway DB
(same pattern as tests/retrieval, minus embeddings — verification needs no
index).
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
def corpus_page(corpus_db):
    """corpus_page(filename, n) -> (text, table_json) for page n of a doc."""
    con = sqlite3.connect(str(corpus_db))

    def get(filename: str, page: int):
        row = con.execute(
            "SELECT id FROM documents WHERE filename = ?", (filename,)
        ).fetchone()
        assert row is not None, f"{filename} not found in ingested documents"
        r = con.execute(
            "SELECT text, table_json FROM snippets WHERE doc_id = ? AND page = ?",
            (row[0], page),
        ).fetchone()
        assert r is not None, f"{filename} page {page} missing from snippets"
        return r[0], r[1]

    return get


@pytest.fixture(scope="session")
def ar_page(corpus_page):
    def get(page: int):
        return corpus_page(AR_FILENAME, page)

    return get
