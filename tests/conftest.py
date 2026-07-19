"""
Shared fixtures for Phase 1 tests.

IMPORTANT: These tests require the 3 corpus PDFs in docs/ and their
.meta.json sidecars. Run `pip install pdfplumber click` before testing.
"""

import json
import shutil
from pathlib import Path

import pytest

# Adjust this path if your project root differs from the location of tests/
DOCS_DIR = Path(__file__).parent.parent / "docs"

# ---------------------------------------------------------------------------
# DB fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def db(tmp_path):
    """Fresh in-memory-equivalent DB for each test (file in tmp_path)."""
    from ingest.store import get_connection, ensure_schema
    conn = get_connection(str(tmp_path / "test.db"))
    ensure_schema(conn)
    yield conn
    conn.close()


# ---------------------------------------------------------------------------
# Corpus fixtures — resolve paths; skip gracefully if docs missing
# ---------------------------------------------------------------------------

def _corpus_doc(name):
    p = DOCS_DIR / name
    if not p.exists():
        pytest.skip(f"Corpus doc not found: {p}")
    return p


@pytest.fixture
def er_aug25():
    return _corpus_doc("ER-Aug25.pdf")


@pytest.fixture
def er_may26():
    return _corpus_doc("ER-May26.pdf")


@pytest.fixture
def ar_fy26():
    return _corpus_doc("AR-FY26.pdf")


@pytest.fixture
def corpus_with_meta(tmp_path):
    """
    Copy all 3 corpus PDFs into tmp_path with correct .meta.json sidecars.
    This is the canonical integration-test corpus — use it for any test
    that needs a populated folder.
    """
    specs = [
        ("ER-Aug25.pdf", {"company": "Hindalco", "quarter": "Q1FY26",
                          "doc_type": "earnings_release"}),
        ("ER-May26.pdf", {"company": "Hindalco", "quarter": "Q4FY26",
                          "doc_type": "earnings_release"}),
        ("AR-FY26.pdf",  {"company": "Hindalco", "quarter": "FY26",
                          "doc_type": "annual_report"}),
    ]
    for filename, meta in specs:
        src = DOCS_DIR / filename
        if not src.exists():
            pytest.skip(f"Corpus doc not found: {src}")
        shutil.copy(src, tmp_path / filename)
        (tmp_path / filename.replace(".pdf", ".meta.json")).write_text(
            json.dumps(meta)
        )
    return tmp_path
