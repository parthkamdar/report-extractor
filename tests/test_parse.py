"""
Unit tests for ingest/parse.py — Work Packet 1B.

These tests open the real corpus PDFs. Run from the project root so that
conftest.py can locate docs/.

All 3 corpus docs must be present. Tests skip automatically if not found.
"""

import json
from pathlib import Path

import pytest

from ingest.parse import PageContent, parse_pdf, read_meta


# ---------------------------------------------------------------------------
# parse_pdf — structural contracts
# ---------------------------------------------------------------------------

class TestParsePdfStructure:
    def test_returns_list(self, er_aug25):
        result = parse_pdf(str(er_aug25))
        assert isinstance(result, list)

    def test_nonempty(self, er_aug25):
        assert len(parse_pdf(str(er_aug25))) > 0

    def test_returns_page_content_instances(self, er_aug25):
        for item in parse_pdf(str(er_aug25)):
            assert isinstance(item, PageContent)

    def test_pages_are_1_indexed(self, er_aug25):
        pages = parse_pdf(str(er_aug25))
        assert pages[0].page == 1

    def test_pages_are_sequential_no_gaps(self, er_aug25):
        pages = parse_pdf(str(er_aug25))
        for i, p in enumerate(pages, start=1):
            assert p.page == i, f"Expected page {i}, got {p.page}"

    def test_text_field_is_always_str_never_none(self, er_aug25):
        for p in parse_pdf(str(er_aug25)):
            assert isinstance(p.text, str), f"Page {p.page}: text is not str"

    def test_tables_field_is_always_list(self, er_aug25):
        for p in parse_pdf(str(er_aug25)):
            assert isinstance(p.tables, list), f"Page {p.page}: tables is not list"

    def test_table_structure_rows_and_cells(self, er_aug25):
        """Tables are list[list[list[str]]]: table → row → cell, all str."""
        for p in parse_pdf(str(er_aug25)):
            for t_idx, table in enumerate(p.tables):
                assert isinstance(table, list), \
                    f"Page {p.page} table {t_idx}: not a list"
                for r_idx, row in enumerate(table):
                    assert isinstance(row, list), \
                        f"Page {p.page} table {t_idx} row {r_idx}: not a list"
                    for c_idx, cell in enumerate(row):
                        assert isinstance(cell, str), \
                            f"Page {p.page} table {t_idx} row {r_idx} cell {c_idx}: not str"

    def test_no_none_cells_in_tables(self, er_aug25):
        """pdfplumber returns None for empty cells — parse_pdf must coerce to ''."""
        for p in parse_pdf(str(er_aug25)):
            for table in p.tables:
                for row in table:
                    for cell in row:
                        assert cell is not None, \
                            f"Page {p.page}: None cell survived; should be empty string"


# ---------------------------------------------------------------------------
# parse_pdf — corpus-specific content checks
# ---------------------------------------------------------------------------

class TestParsePdfContent:
    def test_er_aug25_text_contains_ebitda(self, er_aug25):
        all_text = " ".join(p.text for p in parse_pdf(str(er_aug25)))
        assert "EBITDA" in all_text, "Expected 'EBITDA' somewhere in ER-Aug25"

    def test_er_aug25_text_contains_novelis(self, er_aug25):
        all_text = " ".join(p.text for p in parse_pdf(str(er_aug25)))
        assert "Novelis" in all_text

    def test_er_may26_text_contains_novelis(self, er_may26):
        all_text = " ".join(p.text for p in parse_pdf(str(er_may26)))
        assert "Novelis" in all_text

    def test_ar_fy26_has_460_pages(self, ar_fy26):
        pages = parse_pdf(str(ar_fy26))
        assert len(pages) == 460, \
            f"AR-FY26 expected 460 pages, got {len(pages)}"

    def test_er_text_mostly_nonempty(self, er_aug25):
        """At least 90% of pages should have non-whitespace text."""
        pages = parse_pdf(str(er_aug25))
        nonempty = [p for p in pages if p.text.strip()]
        ratio = len(nonempty) / len(pages)
        assert ratio >= 0.9, \
            f"Only {ratio:.0%} of ER-Aug25 pages have text (expected ≥90%)"

    def test_er_aug25_has_at_least_one_page_with_table(self, er_aug25):
        pages = parse_pdf(str(er_aug25))
        pages_with_tables = [
            p for p in pages
            if any(len(t) >= 2 and len(t[0]) >= 2 for t in p.tables)
        ]
        assert len(pages_with_tables) > 0, \
            "ER-Aug25: no page has a table with ≥2 rows and ≥2 columns"

    def test_er_may26_has_at_least_one_page_with_table(self, er_may26):
        pages = parse_pdf(str(er_may26))
        pages_with_tables = [
            p for p in pages
            if any(len(t) >= 2 and len(t[0]) >= 2 for t in p.tables)
        ]
        assert len(pages_with_tables) > 0, \
            "ER-May26: no page has a table with ≥2 rows and ≥2 columns"


# ---------------------------------------------------------------------------
# read_meta
# ---------------------------------------------------------------------------

class TestReadMeta:
    def test_returns_none_when_no_sidecar(self, tmp_path):
        pdf = tmp_path / "orphan.pdf"
        pdf.write_bytes(b"%PDF-1.0")  # minimal fake PDF
        assert read_meta(str(pdf)) is None

    def test_reads_valid_sidecar(self, tmp_path):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-1.0")
        (tmp_path / "test.meta.json").write_text(
            '{"company": "Hindalco", "quarter": "Q1FY26", "doc_type": "earnings_release"}'
        )
        meta = read_meta(str(pdf))
        assert meta is not None
        assert meta["company"] == "Hindalco"
        assert meta["quarter"] == "Q1FY26"
        assert meta["doc_type"] == "earnings_release"

    def test_returns_none_on_invalid_json(self, tmp_path):
        pdf = tmp_path / "bad.pdf"
        pdf.write_bytes(b"%PDF-1.0")
        (tmp_path / "bad.meta.json").write_text("not json {{{{")
        # Must not raise; logs warning and returns None
        result = read_meta(str(pdf))
        assert result is None

    def test_sidecar_path_derived_from_pdf_stem(self, tmp_path):
        """read_meta must look for <stem>.meta.json, not <stem>.pdf.meta.json."""
        pdf = tmp_path / "ER-Aug25.pdf"
        pdf.write_bytes(b"%PDF-1.0")
        (tmp_path / "ER-Aug25.meta.json").write_text('{"company": "X"}')
        meta = read_meta(str(pdf))
        assert meta["company"] == "X"
