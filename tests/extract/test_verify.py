"""Acceptance tests for extract/verify.py — Packet 3A.

ARCHITECT-OWNED. Agents: read-only. If a test seems wrong, BLOCKED.md and stop.

Synthetic fixtures modelled on measured corpus traps:
  - p282 BRSR block: Al 19.20 / PY 19.40 / Cu 2.18 (row + column disambiguation)
  - five-period columns: same row, five verbatim values (Decision 7 origin)
  - $462 value collision in unrelated context (Decision 22 evidence)
  - ₹229 crore vs 229 unit normalization (Decision 15)
  - period-ambiguous narrative bullet (the $1,756 miss, Decision 14)
Corpus-grounded twins of these tests land in test_verify_corpus.py at 3A review.

FIX-2 (Decision 41): table-mode column matching is normalized EQUALITY, not
token-subset — a superset header ('Q4 FY26' vs variant 'FY26') is a different
period, not decoration. Row matching stays token-subset. Narrative col tokens
stay subset over the window (documented residual, asserted below).
"""
from decimal import Decimal

import pytest

from extract.verify import (
    NARRATIVE_CONTEXT_CHARS,
    CellMatch,
    Table,
    VerifySpec,
    find_in_tables,
    headers_match,
    labels_match,
    normalize_label,
    parse_value,
    values_equivalent,
    verify_cell,
)

# ---------------------------------------------------------------- parse_value

def test_parse_plain_number():
    p = parse_value("1,756")
    assert p is not None
    assert p.magnitude == Decimal("1756")
    assert p.scale == 1 and p.has_scale_word is False
    assert p.currency is None and p.percent is False


def test_parse_currency_and_scale():
    p = parse_value("\u20b9229 crore")
    assert p.magnitude == Decimal("229")
    assert p.scale == Decimal(10) ** 7
    assert p.has_scale_word is True
    assert p.currency == "INR"


def test_parse_usd_symbol():
    p = parse_value("$462")
    assert p.magnitude == Decimal("462")
    assert p.currency == "USD"


def test_parse_parenthesized_negative():
    p = parse_value("(226)")
    assert p.magnitude == Decimal("-226")


def test_parse_percent():
    p = parse_value("19.4%")
    assert p.magnitude == Decimal("19.4")
    assert p.percent is True


def test_parse_unit_tail_ignored():
    p = parse_value("462 per tonne")
    assert p.magnitude == Decimal("462")
    p2 = parse_value("19.20 tCO2e/t")
    assert p2.magnitude == Decimal("19.20")


def test_parse_garbage_is_none():
    assert parse_value("not a number") is None
    assert parse_value("") is None


# ---------------------------------------------------------- values_equivalent

def test_equivalent_comma_and_currency_free():
    assert values_equivalent("$1,756", "1756")


def test_equivalent_trailing_zeros():
    assert values_equivalent("19.20", "19.2")


def test_not_equivalent_close_decimals():
    # The p282 block: 19.20 (Al, CY) vs 19.40 (Al, PY) must never blur.
    assert not values_equivalent("19.20", "19.40")


def test_not_equivalent_magnitude():
    assert not values_equivalent("2.18", "218")


def test_currency_conflict_fails():
    assert not values_equivalent("$462", "\u20b9462")


def test_missing_currency_compatible():
    assert values_equivalent("462", "$462")


def test_decision_15_scale_word_one_side():
    # Model returns '₹229 crore'; table cell prints '229' under a '₹ crore' header.
    assert values_equivalent("\u20b9229 crore", "229")
    assert values_equivalent("229", "\u20b9229 crore")


def test_scale_words_both_sides_must_agree_numerically():
    assert values_equivalent("0.1 crore", "10 lakh")
    assert not values_equivalent("1 crore", "1 lakh")


def test_percent_one_side_compatible():
    assert values_equivalent("19.4%", "19.40")


def test_unparseable_side_fails():
    assert not values_equivalent("n/a", "462")


# ------------------------------------------------- normalize_label / matching

def test_normalize_ton_tonne_drift():
    assert normalize_label("Cost per Ton") == normalize_label("cost per tonne")
    assert normalize_label("shipments in tons") == normalize_label("shipments in tonnes")


def test_normalize_punctuation_to_spaces():
    assert normalize_label("Cost / tonne") == normalize_label("cost tonne")


def test_labels_match_token_subset():
    assert labels_match("aluminium ghg intensity", "Aluminium-specific GHG intensity")
    assert not labels_match("ebitda per tonne", "Employee count")


def test_labels_match_ton_variant():
    assert labels_match("cost per ton", "Cost of production per tonne")


def test_headers_match_is_normalized_equality():
    # FIX-2 (Decision 41): column matching is equality after normalization.
    assert headers_match("FY26", "FY26*")
    assert headers_match("q4 fy26", "Q4 FY26")
    assert not headers_match("FY26", "Q4 FY26")   # superset header = other period
    assert not headers_match("Q4 FY26", "FY26")
    assert not headers_match("", "FY26")


# --------------------------------------------------------------- table fixtures

@pytest.fixture
def brsr_table() -> Table:
    """Synthetic twin of the p282 BRSR block: Al 19.20/19.40, Cu 2.18/2.30."""
    return Table(
        headers=["Parameter", "FY26", "FY25"],
        rows=[
            ["Aluminium-specific GHG intensity (tCO2e/t)", "19.20", "19.40"],
            ["Copper-specific GHG intensity (tCO2e/t)", "2.18", "2.30"],
        ],
    )


@pytest.fixture
def five_period_table() -> Table:
    """Decision 7 origin: every period's value is 'verbatim on page'."""
    return Table(
        headers=["Metric", "Q1", "Q2", "Q3", "Q4", "FY"],
        rows=[["Revenue", "812", "845", "901", "1,756", "4,314"]],
    )


@pytest.fixture
def collision_table() -> Table:
    """$462 printed in an unrelated row on the same page (Decision 22)."""
    return Table(
        headers=["Item", "FY26"],
        rows=[
            ["Permanent employees", "462"],
            ["EBITDA per tonne ($)", "462"],
        ],
    )


# --------------------------------------------------------------- find_in_tables

def test_find_in_tables_locates_all_matches(collision_table):
    hits = find_in_tables("462", [collision_table])
    assert len(hits) == 2
    assert [h.row_label for h in hits] == ["Permanent employees", "EBITDA per tonne ($)"]
    assert all(h.col_index >= 1 for h in hits)


def test_find_in_tables_scan_order_deterministic(brsr_table, five_period_table):
    hits = find_in_tables("19.40", [brsr_table, five_period_table])
    assert [(h.table_index, h.row_index, h.col_index) for h in hits] == [(0, 0, 2)]


# --------------------------------------------------------- verify: table mode

def test_verify_table_pass_correct_cell(brsr_table):
    spec = VerifySpec(
        value="19.20",
        row_label_variants=("aluminium ghg intensity",),
        col_header_variants=("FY26",),
    )
    r = verify_cell(spec, page_text="", tables=[brsr_table])
    assert r.passed and r.mode == "table"
    assert r.source_string == "19.20"
    assert r.matched_row_label == "Aluminium-specific GHG intensity (tCO2e/t)"
    assert r.matched_col_header == "FY26"
    assert r.fail_reason is None


def test_verify_table_wrong_column_fails(brsr_table):
    # 19.40 exists, on the right row — but it is the prior-year column.
    spec = VerifySpec(
        value="19.40",
        row_label_variants=("aluminium ghg intensity",),
        col_header_variants=("FY26",),
    )
    r = verify_cell(spec, page_text="", tables=[brsr_table])
    assert not r.passed and r.mode == "none"
    assert r.fail_reason == "value_found_wrong_column"
    assert r.source_string is None


def test_verify_table_wrong_row_fails(collision_table):
    # 462 verbatim on the page — but the matching-value cell scanned first is
    # employee count. Only the EBITDA row may pass; with a non-matching label
    # variant set, the failure must name the row, not the page.
    spec = VerifySpec(
        value="462",
        row_label_variants=("net debt",),
        col_header_variants=("FY26",),
    )
    r = verify_cell(spec, page_text="", tables=[collision_table])
    assert not r.passed
    assert r.fail_reason == "value_found_wrong_row"


def test_verify_collision_resolved_by_label(collision_table):
    spec = VerifySpec(
        value="$462",
        row_label_variants=("ebitda per tonne",),
        col_header_variants=("FY26",),
    )
    r = verify_cell(spec, page_text="", tables=[collision_table])
    assert r.passed and r.matched_row_label == "EBITDA per tonne ($)"


def test_verify_five_period_trap(five_period_table):
    # Decision 7: '1,756' is verbatim on the page; a bare verbatim check passes
    # the wrong column. The gate must not.
    wrong = VerifySpec(
        value="1,756",
        row_label_variants=("revenue",),
        col_header_variants=("Q1",),
    )
    r = verify_cell(wrong, page_text="", tables=[five_period_table])
    assert not r.passed and r.fail_reason == "value_found_wrong_column"

    right = VerifySpec(
        value="1756",
        row_label_variants=("revenue",),
        col_header_variants=("Q4",),
    )
    r2 = verify_cell(right, page_text="", tables=[five_period_table])
    assert r2.passed and r2.matched_col_header == "Q4"


def test_verify_table_year_variant_rejects_quarter_header():
    # FIX-2, Break 2 regression (Decision 41): under token-subset, 'FY26' ⊆
    # 'Q4 FY26' let a full-year question source a quarter cell. A superset
    # header is a DIFFERENT period; equality must refuse it.
    t = Table(headers=["Metric", "Q4 FY26"], rows=[["Revenue", "1,756"]])
    spec = VerifySpec(
        value="1,756",
        row_label_variants=("revenue",),
        col_header_variants=("FY26",),
    )
    r = verify_cell(spec, page_text="", tables=[t])
    assert not r.passed and r.fail_reason == "value_found_wrong_column"


def test_verify_table_header_equality_survives_decoration():
    # Normalization runs before the equality check: footnote marks and
    # punctuation on the printed header must not defeat a correct match.
    t = Table(headers=["Metric", "FY26*"], rows=[["Revenue", "4,314"]])
    spec = VerifySpec(
        value="4,314",
        row_label_variants=("revenue",),
        col_header_variants=("FY26",),
    )
    r = verify_cell(spec, page_text="", tables=[t])
    assert r.passed and r.matched_col_header == "FY26*"


def test_verify_no_header_requirement_passes_any_column(five_period_table):
    spec = VerifySpec(value="845", row_label_variants=("revenue",), col_header_variants=())
    r = verify_cell(spec, page_text="", tables=[five_period_table])
    assert r.passed and r.matched_col_header == "Q2"


def test_verify_value_absent(brsr_table):
    spec = VerifySpec(value="544", row_label_variants=("aluminium ghg intensity",),
                      col_header_variants=())
    r = verify_cell(spec, page_text="no such number here", tables=[brsr_table])
    assert not r.passed and r.fail_reason == "value_not_on_page"


# ----------------------------------------------------- verify: narrative mode

P45_STYLE = (
    "Our decarbonisation journey continued through the year. "
    "Aluminium-specific GHG intensity stood at 19.20 tCO2e per tonne of "
    "aluminium, reflecting continued efficiency gains across smelters."
)


def test_verify_narrative_pass():
    spec = VerifySpec(
        value="19.20",
        row_label_variants=("aluminium ghg intensity",),
        col_header_variants=(),
    )
    r = verify_cell(spec, page_text=P45_STYLE, tables=[])
    assert r.passed and r.mode == "narrative"
    assert r.source_string is not None
    assert "19.20" in r.source_string
    assert r.source_string in P45_STYLE  # provenance: verbatim substring


def test_verify_narrative_label_too_far():
    far_text = (
        "Aluminium-specific GHG intensity is discussed in the sustainability "
        "section. " + ("Filler sentence about unrelated operations. " * 12)
        + "Meanwhile output reached 19.20 lakh tonnes at the mines."
    )
    # Ensure the fixture actually separates label and value beyond the window.
    assert far_text.index("19.20") - far_text.index("intensity") > NARRATIVE_CONTEXT_CHARS
    spec = VerifySpec(
        value="19.20",
        row_label_variants=("aluminium ghg intensity",),
        col_header_variants=(),
    )
    r = verify_cell(spec, page_text=far_text, tables=[])
    assert not r.passed and r.fail_reason == "label_not_near_value"


def test_verify_narrative_period_ambiguous():
    # The $1,756 lesson: a bullet states the value with the label but no
    # period. When the caller requires a period, this must fail.
    bullet = "Cost of production per tonne for the aluminium segment was $1,756."
    spec = VerifySpec(
        value="1,756",
        row_label_variants=("cost per tonne",),
        col_header_variants=("Q4 FY26",),
    )
    r = verify_cell(spec, page_text=bullet, tables=[])
    assert not r.passed and r.fail_reason == "period_ambiguous"


def test_verify_narrative_with_period_present():
    line = ("In Q4 FY26, cost of production per tonne for the aluminium "
            "segment was $1,756, compared with $1,812 in the prior quarter.")
    spec = VerifySpec(
        value="1,756",
        row_label_variants=("cost per tonne",),
        col_header_variants=("Q4 FY26",),
    )
    r = verify_cell(spec, page_text=line, tables=[])
    assert r.passed and r.mode == "narrative"


def test_verify_narrative_rule_f_single_comparison_passes():
    line = "... in Q1 FY26 EBITDA was 229 versus Q1 FY25 ..."
    spec = VerifySpec(
        value="229",
        row_label_variants=("ebitda",),
        col_header_variants=("Q1 FY26",),
    )
    r = verify_cell(spec, page_text=line, tables=[])
    assert r.passed and r.mode == "narrative"


def test_verify_narrative_rule_f_two_plus_extra_periods_fail():
    line = "In Q1 FY26 EBITDA was 229 compared to Q1 FY25 and Q1 FY24 performance."
    spec = VerifySpec(
        value="229",
        row_label_variants=("ebitda",),
        col_header_variants=("Q1 FY26",),
    )
    r = verify_cell(spec, page_text=line, tables=[])
    assert not r.passed and r.fail_reason == "period_ambiguous"


def test_verify_narrative_rule_f_flattened_table_shape_fails():
    page_text = "GHG Emission Intensity Aluminium (tCO2e/MT)# 19.4 19.39 19.21 19.2 FY26 FY25 FY24 FY23"
    spec19_4 = VerifySpec(
        value="19.4",
        row_label_variants=("ghg intensity",),
        col_header_variants=("FY26",),
    )
    r1 = verify_cell(spec19_4, page_text=page_text, tables=[])
    assert not r1.passed and r1.fail_reason == "period_ambiguous"

    spec19_20 = VerifySpec(
        value="19.20",
        row_label_variants=("ghg intensity",),
        col_header_variants=("FY26",),
    )
    r2 = verify_cell(spec19_20, page_text=page_text, tables=[])
    assert not r2.passed and r2.fail_reason == "period_ambiguous"


def test_table_preferred_over_narrative(brsr_table):
    spec = VerifySpec(
        value="19.20",
        row_label_variants=("aluminium ghg intensity",),
        col_header_variants=("FY26",),
    )
    r = verify_cell(spec, page_text=P45_STYLE, tables=[brsr_table])
    assert r.passed and r.mode == "table"


# ------------------------------------------------------------- determinism

def test_verify_is_deterministic(brsr_table, collision_table):
    spec = VerifySpec(
        value="462",
        row_label_variants=("ebitda per tonne",),
        col_header_variants=("FY26",),
    )
    results = {
        repr(verify_cell(spec, page_text=P45_STYLE, tables=[brsr_table, collision_table]))
        for _ in range(5)
    }
    assert len(results) == 1
