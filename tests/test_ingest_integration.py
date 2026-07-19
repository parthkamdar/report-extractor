"""
Integration tests for ingest/pipeline.py + ingest/cli.py — Work Packet 1C.

These tests require all 3 corpus PDFs and their .meta.json sidecars.
The corpus_with_meta fixture (in conftest.py) creates a clean tmp copy
with sidecars automatically — use it for every test here.

Tests import ingest_folder directly (not via subprocess) so they can
assert on IngestResult and DB state.
"""

import json
from pathlib import Path

import pytest

from ingest.pipeline import IngestResult, compute_sha256, ingest_folder
from ingest.store import get_connection, get_snippets, list_documents


# ---------------------------------------------------------------------------
# compute_sha256
# ---------------------------------------------------------------------------

class TestComputeSha256:
    def test_returns_64_char_hex(self, er_aug25):
        digest = compute_sha256(str(er_aug25))
        assert len(digest) == 64
        assert all(c in "0123456789abcdef" for c in digest)

    def test_deterministic(self, er_aug25):
        assert compute_sha256(str(er_aug25)) == compute_sha256(str(er_aug25))

    def test_different_files_different_digests(self, er_aug25, er_may26):
        assert compute_sha256(str(er_aug25)) != compute_sha256(str(er_may26))


# ---------------------------------------------------------------------------
# ingest_folder — registration
# ---------------------------------------------------------------------------

class TestIngestFolderRegistration:
    def test_all_three_docs_registered(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        result = ingest_folder(str(corpus_with_meta), db_path)
        assert len(result.ingested) == 3
        assert len(result.skipped) == 0
        assert len(result.errors) == 0

        conn = get_connection(db_path)
        assert len(list_documents(conn)) == 3

    def test_correct_metadata_stored(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        docs = {d.filename: d for d in list_documents(conn)}

        er = docs["ER-Aug25.pdf"]
        assert er.company == "Hindalco"
        assert er.quarter == "Q1FY26"
        assert er.doc_type == "earnings_release"

        ar = docs["AR-FY26.pdf"]
        assert ar.company == "Hindalco"
        assert ar.quarter == "FY26"
        assert ar.doc_type == "annual_report"

    def test_page_count_stored(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        docs = {d.filename: d for d in list_documents(conn)}
        assert docs["AR-FY26.pdf"].page_count == 460
        assert docs["ER-Aug25.pdf"].page_count > 0
        assert docs["ER-May26.pdf"].page_count > 0

    def test_sha256_stored(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        for doc in list_documents(conn):
            assert doc.sha256 is not None
            assert len(doc.sha256) == 64


# ---------------------------------------------------------------------------
# ingest_folder — snippets
# ---------------------------------------------------------------------------

class TestIngestFolderSnippets:
    def test_snippets_created_for_every_doc(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        for doc in list_documents(conn):
            snippets = get_snippets(conn, doc.id)
            assert len(snippets) > 0, f"No snippets for {doc.filename}"

    def test_snippet_count_equals_page_count(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        for doc in list_documents(conn):
            snippets = get_snippets(conn, doc.id)
            assert len(snippets) == doc.page_count, \
                f"{doc.filename}: {len(snippets)} snippets ≠ {doc.page_count} pages"

    def test_ar_has_460_snippets(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        docs = {d.filename: d for d in list_documents(conn)}
        ar_snippets = get_snippets(conn, docs["AR-FY26.pdf"].id)
        assert len(ar_snippets) == 460

    def test_snippet_pages_are_sequential(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        for doc in list_documents(conn):
            pages = [s.page for s in get_snippets(conn, doc.id)]
            assert pages == list(range(1, len(pages) + 1)), \
                f"{doc.filename}: pages are not sequential starting at 1"

    def test_provenance_complete_no_nulls(self, corpus_with_meta, tmp_path):
        """Every snippet row must have doc_id, page, and text (never NULL)."""
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        bad = conn.execute(
            "SELECT COUNT(*) FROM snippets "
            "WHERE doc_id IS NULL OR page IS NULL OR text IS NULL"
        ).fetchone()[0]
        assert bad == 0, f"{bad} snippets have NULL provenance fields"

    def test_er_snippets_contain_ebitda(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        docs = {d.filename: d for d in list_documents(conn)}
        er_snippets = get_snippets(conn, docs["ER-Aug25.pdf"].id)
        all_text = " ".join(s.text for s in er_snippets)
        assert "EBITDA" in all_text, \
            "ER-Aug25 snippets do not contain 'EBITDA'"

    def test_er_has_pages_with_table_json(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        docs = {d.filename: d for d in list_documents(conn)}
        er_snippets = get_snippets(conn, docs["ER-Aug25.pdf"].id)
        pages_with_tables = [
            s for s in er_snippets
            if s.table_json and any(
                len(t) >= 2 and len(t[0]) >= 2
                for t in json.loads(s.table_json)
            )
        ]
        assert len(pages_with_tables) > 0, \
            "ER-Aug25: no snippets with structural tables (≥2×2)"

    def test_table_json_is_valid_json_when_present(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        for row in conn.execute(
            "SELECT page, table_json FROM snippets WHERE table_json IS NOT NULL LIMIT 100"
        ):
            try:
                parsed = json.loads(row[1])
                assert isinstance(parsed, list)
            except json.JSONDecodeError:
                pytest.fail(f"Invalid JSON in table_json for page {row[0]}")


# ---------------------------------------------------------------------------
# Dedupe / re-ingest
# ---------------------------------------------------------------------------

class TestDedupe:
    def test_reingest_returns_all_skipped(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        result2 = ingest_folder(str(corpus_with_meta), db_path)
        assert len(result2.ingested) == 0
        assert len(result2.skipped) == 3
        assert len(result2.errors) == 0

    def test_reingest_does_not_duplicate_documents(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        assert len(list_documents(conn)) == 3

    def test_reingest_does_not_duplicate_snippets(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        count_after_first = conn.execute(
            "SELECT COUNT(*) FROM snippets"
        ).fetchone()[0]

        ingest_folder(str(corpus_with_meta), db_path)
        count_after_second = conn.execute(
            "SELECT COUNT(*) FROM snippets"
        ).fetchone()[0]

        assert count_after_first == count_after_second

    def test_doc_ids_unchanged_after_reingest(self, corpus_with_meta, tmp_path):
        db_path = str(tmp_path / "t.db")
        ingest_folder(str(corpus_with_meta), db_path)
        conn = get_connection(db_path)
        first_ids = {d.sha256: d.id for d in list_documents(conn)}

        ingest_folder(str(corpus_with_meta), db_path)
        second_ids = {d.sha256: d.id for d in list_documents(conn)}

        assert first_ids == second_ids


# ---------------------------------------------------------------------------
# Robustness
# ---------------------------------------------------------------------------

class TestRobustness:
    def test_empty_folder_returns_empty_result(self, tmp_path):
        db_path = str(tmp_path / "empty.db")
        result = ingest_folder(str(tmp_path), db_path)
        assert result.ingested == []
        assert result.skipped == []
        assert result.errors == []

    def test_non_pdf_files_ignored(self, tmp_path):
        (tmp_path / "readme.txt").write_text("ignore me")
        (tmp_path / "data.csv").write_text("a,b\n1,2")
        db_path = str(tmp_path / "t.db")
        result = ingest_folder(str(tmp_path), db_path)
        assert result.ingested == []

    def test_corrupted_pdf_goes_to_errors_not_crash(self, tmp_path):
        bad = tmp_path / "corrupt.pdf"
        bad.write_bytes(b"this is not a pdf")
        (tmp_path / "corrupt.meta.json").write_text(
            '{"company": "X", "quarter": "Q1FY26", "doc_type": "earnings_release"}'
        )
        db_path = str(tmp_path / "t.db")
        result = ingest_folder(str(tmp_path), db_path)
        # Must not raise; must record the error
        assert len(result.errors) == 1
        assert "corrupt.pdf" in result.errors[0][0]

    def test_missing_meta_sidecar_ingests_with_null_metadata(
        self, corpus_with_meta, tmp_path
    ):
        """Remove one sidecar — doc must still ingest with null company/quarter."""
        (corpus_with_meta / "ER-Aug25.meta.json").unlink()
        db_path = str(tmp_path / "t.db")
        result = ingest_folder(str(corpus_with_meta), db_path)
        assert len(result.errors) == 0, \
            "Missing sidecar should not produce an error"
        conn = get_connection(db_path)
        docs = {d.filename: d for d in list_documents(conn)}
        er = docs["ER-Aug25.pdf"]
        assert er.company is None
        assert er.quarter is None
        assert er.doc_type is None
