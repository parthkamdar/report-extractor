"""tests/extract/test_verify_fix2.py — ARCHITECT-OWNED. Read-only for agents.

Acceptance gate for PACKET 3A-FIX-2 (vacant-header compaction rule).

Every corpus assertion was measured against the real pages via proto_fix2c.py
before being written (Decision 23). The synthetic shapes were measured against
the shipped verify.py: on the D1 shape, committed code offers 544 under BOTH
'Q4 FY26' and 'Q3 FY26' and verify_cell returns passed=True for the wrong
quarter. These tests FAIL against the current verify.py — that is the point.

Contract under test (PACKET-3A-FIX-2 §3):
  B1  the FIX-1 arity guard is unchanged, counted over the FULL row and FULL
      header list (index 0 included — the measured ER offset is
      label-inclusive). When it fires, a compacted (header, cell) pair may be
      emitted ONLY for a cell whose exact-position header is empty.
  B2  consequently no cell is ever offered under two different NON-EMPTY
      headers. The empty-header exact-position pair may still be present and
      is harmless: an empty header matches no col_header_variant.
"""
import pytest

from extract.verify import (
    Table,
    VerifySpec,
    find_in_tables,
    tables_from_json,
    verify_cell,
)

ER_MAY = "ER-May26.pdf"
ER_AUG = "ER-Aug25.pdf"


def periods(hits):
    """Non-empty column headers a value was offered under."""
    return {h.col_header.strip() for h in hits if h.col_header.strip()}


# --------------------------------------------------------------- D1: the hole

@pytest.fixture
def d1_shape():
    """Sparse DATA row whose emptiness is masked by the row label.

    Non-empty headers = 3 (idx 1,2,3); non-empty cells = 3 (idx 0,1,3) — the
    label at index 0 compensates for the hole at index 2, so the arity guard
    fires on a row it must not touch. Measured against shipped code: 544 is
    offered under Q4 FY26 AND Q3 FY26.
    """
    return Table(
        headers=["", "Q4 FY26", "Q3 FY26", "FY26"],
        rows=[["Novelis EBITDA/tonne", "544", "", "462"]],
    )


def test_d1_sparse_row_not_reattributed(d1_shape):
    """The whole packet in one assertion: a cell that already has a real
    header must never be offered under a different one."""
    assert periods(find_in_tables("544", [d1_shape])) == {"Q4 FY26"}


def test_d1_wrong_quarter_trap_holds(d1_shape):
    r = verify_cell(
        VerifySpec("544", ("ebitda tonne",), ("Q3 FY26",)), "", [d1_shape]
    )
    assert not r.passed
    assert r.fail_reason == "value_found_wrong_column"


def test_d1_correct_quarter_still_verifies(d1_shape):
    r = verify_cell(
        VerifySpec("544", ("ebitda tonne",), ("Q4 FY26",)), "", [d1_shape]
    )
    assert r.passed and r.mode == "table"
    assert r.matched_col_header == "Q4 FY26"


def test_d1_second_value_in_same_row_also_unshifted(d1_shape):
    assert periods(find_in_tables("462", [d1_shape])) == {"FY26"}


# ------------------------------------------- offset repair must be preserved

@pytest.fixture
def offset_shape():
    """The measured ER pathology: the ENTIRE row including the label is
    shifted one column left of the headers. Non-empty headers at 1,4,7,10;
    non-empty cells at 0,3,6,9. Compaction must still repair this."""
    return Table(
        headers=["", "Particulars", "", "", "UOM", "", "", "Q4 FY25", "", "", "Q4 FY26", ""],
        rows=[["EBITDA/tonne", "", "", "$/tonne", "", "", "494", "", "", "544", "", ""]],
    )


def test_offset_repair_survives(offset_shape):
    r = verify_cell(
        VerifySpec("544", ("ebitda tonne",), ("Q4 FY26",)), "", [offset_shape]
    )
    assert r.passed and r.mode == "table"
    assert r.matched_col_header == "Q4 FY26"


def test_offset_repair_single_period(offset_shape):
    assert periods(find_in_tables("544", [offset_shape])) == {"Q4 FY26"}
    assert periods(find_in_tables("494", [offset_shape])) == {"Q4 FY25"}


def test_offset_wrong_quarter_trap_holds(offset_shape):
    r = verify_cell(
        VerifySpec("544", ("ebitda tonne",), ("Q4 FY25",)), "", [offset_shape]
    )
    assert not r.passed
    assert r.fail_reason == "value_found_wrong_column"


def test_genuinely_sparse_row_fails_closed():
    """Arity mismatch — guard must not fire at all."""
    sparse = Table(
        headers=["Metric", "Q1", "Q2", "Q3", "Q4"],
        rows=[["Revenue", "812", "", "901", "1,756"]],
    )
    assert periods(find_in_tables("901", [sparse])) == {"Q3"}
    assert periods(find_in_tables("1,756", [sparse])) == {"Q4"}


def test_vacant_rule_does_not_invent_headers():
    """A row where every cell already has a real header: compaction must add
    nothing at all, even though the arity guard fires."""
    aligned = Table(
        headers=["Metric", "Q3 FY26", "Q4 FY26"],
        rows=[["EBITDA", "8,543", "11,197"]],
    )
    assert periods(find_in_tables("8,543", [aligned])) == {"Q3 FY26"}
    assert periods(find_in_tables("11,197", [aligned])) == {"Q4 FY26"}


# ------------------------------------------------------- corpus regressions

@pytest.mark.parametrize(
    "doc,page_no,value,expected",
    [
        (ER_MAY, 4, "1,756", "Q4 FY26"),   # exact position, no compaction
        (ER_MAY, 4, "544", "Q4 FY26"),     # offset repair
        (ER_MAY, 4, "462", "FY26"),        # offset repair, full year
        (ER_MAY, 3, "11.69", "Q4 FY26"),   # intra-table misalignment
        (ER_AUG, 3, "8,673", "Q1 FY26"),   # intra-table misalignment
        (ER_MAY, 5, "907", "Q4 FY26"),     # offset repair
    ],
)
def test_corpus_single_period_attribution(corpus_page, doc, page_no, value, expected):
    """Each acceptance-critical value is offered under exactly one period."""
    _, tj = corpus_page(doc, page_no)
    hits = find_in_tables(value, tables_from_json(tj))
    assert periods(hits) == {expected}


def test_corpus_no_header_conflict_within_a_row(corpus_page):
    """No compacted pair may assign a non-empty header that another column of
    the same row already claims for the same value (PACKET §7)."""
    for doc, page_no in ((ER_MAY, 3), (ER_MAY, 4), (ER_MAY, 5), (ER_AUG, 3)):
        _, tj = corpus_page(doc, page_no)
        for table in tables_from_json(tj):
            for row in table.rows:
                one_row = Table(headers=table.headers, rows=[row])
                for cell_text in {c for c in row if c.strip()}:
                    by_header: dict[str, set[int]] = {}
                    for h in find_in_tables(cell_text, [one_row]):
                        if h.col_header.strip():
                            by_header.setdefault(h.col_header.strip(), set()).add(
                                h.col_index
                            )
                    for header, cols in by_header.items():
                        assert len(cols) == 1, (
                            f"{doc} p{page_no}: {cell_text!r} offered under "
                            f"{header!r} from columns {sorted(cols)}"
                        )


def test_corpus_same_label_cross_segment_still_separable(corpus_page):
    """$544 and $1,756 both sit on an 'EBITDA/tonne' row of ER-May26 p4, in
    different tables. The gate confirms label + period; segment attribution
    rides on label-map keying (Phase 3C/4). Pinned so the distinction cannot
    quietly collapse."""
    _, tj = corpus_page(ER_MAY, 4)
    tables = tables_from_json(tj)
    t544 = {h.table_index for h in find_in_tables("544", tables)}
    t1756 = {h.table_index for h in find_in_tables("1,756", tables)}
    assert t544 and t1756
    assert t544.isdisjoint(t1756)
