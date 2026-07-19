"""
Unit tests for ingest/store.py — Work Packet 1A.

Tests run against a real SQLite file in tmp_path (no mocking).
No PDF files required here.
"""

import json
import sqlite3

import pytest

from ingest.store import (
    DocumentRecord,
    SnippetRecord,
    commit,
    doc_exists,
    get_connection,
    get_snippets,
    insert_document,
    insert_snippet,
    list_documents,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_doc(**overrides) -> DocumentRecord:
    defaults = dict(
        sha256="abc123deadbeef",
        path="/tmp/test.pdf",
        filename="test.pdf",
        company="Acme",
        quarter="Q1FY26",
        doc_type="earnings_release",
        ingested_at="2026-07-17T00:00:00Z",
        page_count=10,
    )
    defaults.update(overrides)
    return DocumentRecord(**defaults)


def make_snippet(doc_id: int, **overrides) -> SnippetRecord:
    defaults = dict(doc_id=doc_id, page=1, text="hello world", table_json=None)
    defaults.update(overrides)
    return SnippetRecord(**defaults)


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

class TestSchema:
    def test_tables_created(self, db):
        cur = db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in cur}
        assert "documents" in tables
        assert "snippets" in tables

    def test_ensure_schema_is_idempotent(self, tmp_path):
        from ingest.store import ensure_schema
        conn = get_connection(str(tmp_path / "idempotent.db"))
        ensure_schema(conn)
        ensure_schema(conn)   # second call must not raise
        conn.close()

    def test_foreign_keys_enabled(self, db):
        result = db.execute("PRAGMA foreign_keys").fetchone()[0]
        assert result == 1

    def test_wal_mode(self, db):
        mode = db.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode == "wal"

    def test_doc_type_check_constraint_rejects_invalid(self, db):
        doc = make_doc(doc_type="invoice")
        with pytest.raises(Exception):
            insert_document(db, doc)

    def test_doc_type_null_allowed(self, db):
        doc = make_doc(doc_type=None)
        doc_id = insert_document(db, doc)
        assert doc_id >= 1


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------

class TestDocumentInsert:
    def test_doc_does_not_exist_before_insert(self, db):
        assert not doc_exists(db, "abc123deadbeef")

    def test_insert_returns_int_id(self, db):
        doc_id = insert_document(db, make_doc())
        assert isinstance(doc_id, int)
        assert doc_id >= 1

    def test_doc_exists_after_insert(self, db):
        insert_document(db, make_doc())
        assert doc_exists(db, "abc123deadbeef")

    def test_sha256_unique_constraint(self, db):
        insert_document(db, make_doc())
        with pytest.raises(Exception):
            insert_document(db, make_doc())   # same sha256

    def test_different_sha256_allowed(self, db):
        id1 = insert_document(db, make_doc(sha256="aaa", filename="a.pdf"))
        id2 = insert_document(db, make_doc(sha256="bbb", filename="b.pdf"))
        assert id1 != id2

    def test_all_fields_stored(self, db):
        insert_document(db, make_doc(
            sha256="xyz", path="/p/file.pdf", filename="file.pdf",
            company="Hindalco", quarter="Q4FY26", doc_type="annual_report",
            ingested_at="2026-07-17T10:00:00Z", page_count=460
        ))
        row = db.execute(
            "SELECT * FROM documents WHERE sha256='xyz'"
        ).fetchone()
        assert row is not None
        # Spot-check a few fields
        assert "file.pdf" in str(row)
        assert "Hindalco" in str(row)
        assert "460" in str(row)


class TestListDocuments:
    def test_empty_when_no_docs(self, db):
        assert list_documents(db) == []

    def test_returns_all_docs(self, db):
        insert_document(db, make_doc(sha256="aaa", filename="a.pdf"))
        insert_document(db, make_doc(sha256="bbb", filename="b.pdf"))
        docs = list_documents(db)
        assert len(docs) == 2

    def test_ordered_by_id_ascending(self, db):
        insert_document(db, make_doc(sha256="aaa", filename="a.pdf"))
        insert_document(db, make_doc(sha256="bbb", filename="b.pdf"))
        docs = list_documents(db)
        assert docs[0].id < docs[1].id

    def test_returned_records_have_id_set(self, db):
        insert_document(db, make_doc())
        docs = list_documents(db)
        assert docs[0].id is not None
        assert isinstance(docs[0].id, int)

    def test_fields_round_trip(self, db):
        insert_document(db, make_doc(
            sha256="rt", filename="rt.pdf", company="TestCo",
            quarter="Q2FY26", doc_type="investor_deck", page_count=30
        ))
        doc = list_documents(db)[0]
        assert doc.sha256 == "rt"
        assert doc.filename == "rt.pdf"
        assert doc.company == "TestCo"
        assert doc.quarter == "Q2FY26"
        assert doc.doc_type == "investor_deck"
        assert doc.page_count == 30


# ---------------------------------------------------------------------------
# Snippets
# ---------------------------------------------------------------------------

class TestSnippetInsert:
    def test_insert_and_retrieve(self, db):
        doc_id = insert_document(db, make_doc())
        insert_snippet(db, make_snippet(doc_id, page=1, text="page one"))
        commit(db)
        snippets = get_snippets(db, doc_id)
        assert len(snippets) == 1
        assert snippets[0].page == 1
        assert snippets[0].text == "page one"

    def test_table_json_null(self, db):
        doc_id = insert_document(db, make_doc())
        insert_snippet(db, make_snippet(doc_id, table_json=None))
        commit(db)
        assert get_snippets(db, doc_id)[0].table_json is None

    def test_table_json_round_trip(self, db):
        tables = [[["H1", "H2"], ["v1", "v2"]], [["A", "B", "C"]]]
        doc_id = insert_document(db, make_doc())
        insert_snippet(db, make_snippet(doc_id, table_json=json.dumps(tables)))
        commit(db)
        result = get_snippets(db, doc_id)[0]
        assert json.loads(result.table_json) == tables

    def test_multiple_pages_stored(self, db):
        doc_id = insert_document(db, make_doc())
        for page in range(1, 6):
            insert_snippet(db, make_snippet(doc_id, page=page, text=f"page {page}"))
        commit(db)
        snippets = get_snippets(db, doc_id)
        assert len(snippets) == 5

    def test_snippets_ordered_by_page(self, db):
        doc_id = insert_document(db, make_doc())
        for page in [3, 1, 2]:
            insert_snippet(db, make_snippet(doc_id, page=page))
        commit(db)
        pages = [s.page for s in get_snippets(db, doc_id)]
        assert pages == [1, 2, 3]

    def test_get_snippets_is_doc_scoped(self, db):
        id1 = insert_document(db, make_doc(sha256="aaa", filename="a.pdf"))
        id2 = insert_document(db, make_doc(sha256="bbb", filename="b.pdf"))
        insert_snippet(db, make_snippet(id1, text="doc1"))
        insert_snippet(db, make_snippet(id2, text="doc2"))
        commit(db)
        assert len(get_snippets(db, id1)) == 1
        assert get_snippets(db, id1)[0].text == "doc1"
        assert len(get_snippets(db, id2)) == 1

    def test_unique_doc_page_constraint(self, db):
        doc_id = insert_document(db, make_doc())
        insert_snippet(db, make_snippet(doc_id, page=1))
        commit(db)
        with pytest.raises(Exception):
            insert_snippet(db, make_snippet(doc_id, page=1))  # duplicate page
            commit(db)

    def test_empty_snippets_for_unknown_doc(self, db):
        assert get_snippets(db, 9999) == []

    def test_snippet_text_empty_string_allowed(self, db):
        doc_id = insert_document(db, make_doc())
        insert_snippet(db, make_snippet(doc_id, text=""))
        commit(db)
        assert get_snippets(db, doc_id)[0].text == ""
