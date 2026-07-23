"""tests/extract/test_verify_corpus.py — ARCHITECT-OWNED. Read-only for agents.

Real-corpus twins of the synthetic suite, pinned to MEASURED behavior on the
Hindalco AR (pages 44, 45, 282) via a prototype run against actual page dumps
(Decision 23: measure, don't predict). Every assertion here was validated
against the real stored text before being written down.

Deliberately NOT pinned here: the p282 sign-absorption behavior ('(tCO2e/MT)-
2.18' parsing as -2.18 -> value_not_on_page) and any table-mode behavior on
BRSR-style degenerate table_json. Both are addressed in packet 3A-FIX-1; their
tests land with that fix so this file never has to flip.
"""
import pytest

from extract.verify import (
    VerifySpec,
    find_in_tables,
    tables_from_json,
    verify_cell,
)


@pytest.fixture(scope="module")
def p44(ar_page):
    return ar_page(44)


@pytest.fixture(scope="module")
def p45(ar_page):
    return ar_page(45)


@pytest.fixture(scope="module")
def p282(ar_page):
    return ar_page(282)


# ------------------------------------------------------------- adapter reality

def test_adapter_parses_real_brsr_table_json(p282):
    """Real stored format is a list of row-lists; must adapt without crashing."""
    _, table_json = p282
    tables = tables_from_json(table_json)
    assert len(tables) >= 1


def test_adapter_degenerate_tables_fail_closed(p282):
    """pdfplumber captured p282's BRSR tables as single-column, label-less rows
    (FY25 column and parameter labels lost). Table mode must find NOTHING here
    rather than something wrong — the gate degrades to narrative, never
    fabricates. (Ingest parse quality on BRSR pages is a known limitation,
    recorded for Phase 5; ingest is sealed and this test documents, not fixes.)
    """
    _, table_json = p282
    tables = tables_from_json(table_json)
    assert find_in_tables("19.20", tables) == []
    assert find_in_tables("2.18", tables) == []


# --------------------------------------------------- p45: narrative (MD letter)

def test_p45_ghg_narrative_pass(p45):
    """The genuinely hard needle: 19.20 verifies on its narrative page."""
    text, _ = p45
    r = verify_cell(
        VerifySpec("19.20", ("aluminium ghg intensity",), ()), text, []
    )
    assert r.passed and r.mode == "narrative"
    assert r.source_string is not None
    assert "19.20" in r.source_string
    assert r.source_string in text  # provenance: verbatim substring, always


def test_p45_hyphen_newline_label_normalized(p45):
    """The printed label is literally 'Aluminium-\\nspecific GHG intensity'
    (line break inside the word, courtesy of pymupdf). Normalization must see
    through it — this is the exact string that broke a naive grep during 3A
    closeout, so it stays pinned forever."""
    text, _ = p45
    assert "Aluminium-\nspecific" in text  # the raw reality this test defends
    r = verify_cell(
        VerifySpec("19.20", ("aluminium specific ghg intensity",), ()), text, []
    )
    assert r.passed


def test_p45_period_requirement_is_conservative(p45):
    """The MD letter states 19.20 without naming FY 2025-26 within window
    range. With a period required, the gate must refuse rather than assume —
    the $1,756 lesson (Decision 14) applied to a real page."""
    text, _ = p45
    r = verify_cell(
        VerifySpec("19.20", ("aluminium ghg intensity",), ("FY 2025-26",)),
        text,
        [],
    )
    assert not r.passed
    assert r.fail_reason == "period_ambiguous"


def test_p45_prior_year_value_absent(p45):
    """19.40 (the PY figure) is not printed on p45; the gate must say exactly
    that — never blur 19.20/19.40 (they differ, and that difference is the
    whole point of the p282 disambiguation block)."""
    text, _ = p45
    r = verify_cell(
        VerifySpec("19.40", ("aluminium ghg intensity",), ()), text, []
    )
    assert not r.passed
    assert r.fail_reason == "value_not_on_page"


# -------------------------------------------- p282: flattened BRSR table text

def test_p282_flattened_table_narrative_pass(p282):
    """With table mode inert (degenerate table_json), the value still verifies
    through the flattened table text with its adjacent 'Aluminium (tCO2e/MT)'
    label — the second of the two legitimate GHG pages (Decision 22)."""
    text, table_json = p282
    r = verify_cell(
        VerifySpec("19.20", ("aluminium ghg intensity",), ()),
        text,
        tables_from_json(table_json),
    )
    assert r.passed and r.mode == "narrative"
    assert r.source_string in text


# ------------------------------------------------------- p44: $462 collisions

def test_p44_novelis_ebitda_per_tonne_pass(p44):
    text, _ = p44
    r = verify_cell(VerifySpec("462", ("ebitda per tonne",), ()), text, [])
    assert r.passed and r.mode == "narrative"
    assert r.source_string in text


def test_p44_currency_compatibility(p44):
    """Model may return '$462'; page prints '$462 per tonne'. Must match."""
    text, _ = p44
    r = verify_cell(VerifySpec("$462", ("ebitda per tonne",), ()), text, [])
    assert r.passed


def test_p44_wrong_label_rejected(p44):
    """$462 appears in 5 unrelated contexts across the AR (Decision 22). On
    the collision-adjacent page itself, a wrong label must fail — this is
    cell-context verification doing the load-bearing work of Decision 7."""
    text, _ = p44
    r = verify_cell(VerifySpec("462", ("employee count",), ()), text, [])
    assert not r.passed
    assert r.fail_reason == "label_not_near_value"


def test_p44_nearby_label_outside_window_rejected(p44):
    """'Net Debt-to-EBITDA' is printed on this page but beyond the +-300 char
    window from 462 — measured. Proximity means proximity."""
    text, _ = p44
    r = verify_cell(VerifySpec("462", ("net debt",), ()), text, [])
    assert not r.passed
    assert r.fail_reason == "label_not_near_value"


def test_p44_novelis_adjusted_ebitda_pass(p44):
    text, _ = p44
    r = verify_cell(
        VerifySpec("1,645", ("novelis adjusted ebitda",), ()), text, []
    )
    assert r.passed
