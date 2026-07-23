"""tests/extract/test_verify_fix1.py — ARCHITECT-OWNED. Read-only for agents.

Acceptance gate for PACKET 3A-FIX-1 (narrative sign adjacency + table
compaction). Every corpus assertion below was measured against the real pages
via an offline prototype before being written (Decision 23). These tests FAIL
against the unfixed verify.py — that is the point; they go green when the fix
is implemented to contract.
"""
import pytest

from extract.verify import (
    Table,
    VerifySpec,
    find_in_tables,
    values_equivalent,
    verify_cell,
    tables_from_json,
)

ER_MAY = "ER-May26.pdf"
ER_AUG = "ER-Aug25.pdf"


# ----------------------------------------------- sign adjacency (unit level)

def test_separator_hyphen_not_a_sign_in_narrative():
    """'Copper (tCO2e/MT)- 2.18' prints a POSITIVE 2.18; the glued layout
    hyphen must not be absorbed as a minus (the p282 false 'value_not_on_page'
    defect)."""
    text = "Copper (tCO2e/MT)- 2.18 for the reporting year."
    r = verify_cell(VerifySpec("2.18", ("copper",), ()), text, [])
    assert r.passed and r.mode == "narrative"


def test_spaced_dash_before_number_not_a_sign():
    text = "Aluminium (tCO2e/MT) - 19.40 in the prior year."
    r = verify_cell(VerifySpec("19.40", ("aluminium",), ()), text, [])
    assert r.passed


def test_parenthesized_negative_still_negative():
    assert values_equivalent("-226", "(226)")
    text = "a segment loss of (226) crore was recorded"
    r = verify_cell(VerifySpec("-226", ("segment loss",), ()), text, [])
    assert r.passed


def test_true_adjacent_minus_still_a_sign():
    text = "temperature anomaly of -226 units was observed"
    r = verify_cell(VerifySpec("-226", ("temperature anomaly",), ()), text, [])
    assert r.passed
    r2 = verify_cell(VerifySpec("226", ("temperature anomaly",), ()), text, [])
    assert not r2.passed  # -226 is not 226


# -------------------------------------------- compaction (synthetic, guarded)

@pytest.fixture
def offset_table():
    """The measured ER pathology: labels in col 0, values shifted one left of
    their headers, empty-string padding everywhere."""
    return Table(
        headers=["", "Particulars", "", "", "UOM", "", "", "Q4 FY25", "", "", "Q4 FY26", ""],
        rows=[
            ["EBITDA/tonne", "", "", "$/tonne", "", "", "494", "", "", "544", "", ""],
        ],
    )


def test_compaction_repairs_offset_table(offset_table):
    r = verify_cell(
        VerifySpec("544", ("ebitda tonne",), ("Q4 FY26",)), "", [offset_table]
    )
    assert r.passed and r.mode == "table"
    assert r.matched_col_header == "Q4 FY26"
    assert r.source_string == "544"


def test_compaction_preserves_wrong_column_trap(offset_table):
    r = verify_cell(
        VerifySpec("544", ("ebitda tonne",), ("Q4 FY25",)), "", [offset_table]
    )
    assert not r.passed
    assert r.fail_reason == "value_found_wrong_column"


def test_sparse_row_arity_guard_blocks_repairing():
    """A row with a genuinely missing value must NOT be compaction-repaired —
    re-pairing a sparse row shifts periods, which is exactly the fabrication
    direction the gate exists to prevent. Exact position only; fails closed."""
    sparse = Table(
        headers=["Metric", "Q1", "Q2", "Q3", "Q4"],
        rows=[["Revenue", "812", "", "901", "1,756"]],
    )
    hits = find_in_tables("901", [sparse])
    assert [(h.col_header, h.cell_text) for h in hits] == [("Q3", "901")]
    r = verify_cell(VerifySpec("1,756", ("revenue",), ("Q3",)), "", [sparse])
    assert not r.passed and r.fail_reason == "value_found_wrong_column"


# --------------------------------------- corpus: the acceptance-critical set

def test_er_may_p4_upstream_1756_exact_position(corpus_page):
    """$1,756 (Al Upstream EBITDA/t, Q4 FY26) — the Decision-14 value —
    verifies in TABLE mode with row label and period header attached."""
    text, tj = corpus_page(ER_MAY, 4)
    r = verify_cell(
        VerifySpec("1,756", ("ebitda tonne",), ("Q4 FY26",)),
        text,
        tables_from_json(tj),
    )
    assert r.passed and r.mode == "table"
    assert r.matched_col_header == "Q4 FY26"


def test_er_may_p4_wrong_quarter_trap(corpus_page):
    text, tj = corpus_page(ER_MAY, 4)
    r = verify_cell(
        VerifySpec("1,756", ("ebitda tonne",), ("Q3 FY26",)),
        text,
        tables_from_json(tj),
    )
    assert not r.passed
    assert r.fail_reason == "value_found_wrong_column"


def test_er_may_p4_novelis_544_via_compaction(corpus_page):
    """$544 lives in an offset Novelis table — verifiable only through
    compaction. Same label ('EBITDA/tonne') as the $1,756 row on the SAME
    page: the same-label cross-segment reality the label map exists for."""
    text, tj = corpus_page(ER_MAY, 4)
    r = verify_cell(
        VerifySpec("544", ("ebitda tonne",), ("Q4 FY26",)),
        text,
        tables_from_json(tj),
    )
    assert r.passed and r.mode == "table"
    assert r.matched_col_header == "Q4 FY26"


def test_er_may_p4_novelis_544_wrong_quarter_trap(corpus_page):
    text, tj = corpus_page(ER_MAY, 4)
    r = verify_cell(
        VerifySpec("544", ("ebitda tonne",), ("Q4 FY25",)),
        text,
        tables_from_json(tj),
    )
    assert not r.passed
    assert r.fail_reason == "value_found_wrong_column"


def test_er_may_p4_novelis_462_full_year(corpus_page):
    text, tj = corpus_page(ER_MAY, 4)
    r = verify_cell(
        VerifySpec("462", ("ebitda tonne",), ("FY26",)),
        text,
        tables_from_json(tj),
    )
    assert r.passed and r.mode == "table"


def test_er_may_p3_eps_misaligned_cell_repaired(corpus_page):
    """EPS 11.69 sits in a cell whose exact-position header is '' (intra-table
    misalignment). Compaction pairs it to Q4 FY26; the Q3 trap still holds."""
    text, tj = corpus_page(ER_MAY, 3)
    tables = tables_from_json(tj)
    r = verify_cell(VerifySpec("11.69", ("eps basic",), ("Q4 FY26",)), text, tables)
    assert r.passed and r.mode == "table"
    r2 = verify_cell(VerifySpec("11.69", ("eps basic",), ("Q3 FY26",)), text, tables)
    assert not r2.passed and r2.fail_reason == "value_found_wrong_column"


def test_er_aug_p3_consolidated_ebitda_repaired(corpus_page):
    text, tj = corpus_page(ER_AUG, 3)
    r = verify_cell(
        VerifySpec("8,673", ("ebitda",), ("Q1 FY26",)),
        text,
        tables_from_json(tj),
    )
    assert r.passed and r.mode == "table"


def test_er_may_p5_downstream_226_narrative(corpus_page):
    """$226 (Downstream EBITDA/t) prints only as a bullet on p5 — narrative
    mode with the segment-bearing label."""
    text, tj = corpus_page(ER_MAY, 5)
    r = verify_cell(
        VerifySpec("226", ("downstream ebitda tonne",), ()),
        text,
        tables_from_json(tj),
    )
    assert r.passed and r.mode == "narrative"


def test_er_may_p5_copper_907_via_compaction(corpus_page):
    text, tj = corpus_page(ER_MAY, 5)
    r = verify_cell(
        VerifySpec("907", ("segment ebitda",), ("Q4 FY26",)),
        text,
        tables_from_json(tj),
    )
    assert r.passed and r.mode == "table"


def test_ar_p282_sign_regression_resurrected(ar_page):
    """Post-fix, the values glued to layout hyphens are findable again. The
    period-required variants remain conservatively period_ambiguous on this
    flattened page (headers ~4,000 chars away — measured); table mode via ER
    pages is the period-answering path, not BRSR narrative."""
    text, tj = ar_page(282)
    tables = tables_from_json(tj)
    r = verify_cell(VerifySpec("2.18", ("copper",), ()), text, tables)
    assert r.passed and r.mode == "narrative"
    r2 = verify_cell(
        VerifySpec("19.40", ("aluminium",), ("FY 2024-25",)), text, tables
    )
    assert not r2.passed and r2.fail_reason == "period_ambiguous"
