"""
Gate 2C — windowing + full ground-truth acceptance.

ARCHITECT-OWNED. Agents must never modify this file or ground_truth.json.

Contract under test (Packet 2C):
    retrieval.windows.best_window(text, terms, *, window_chars=1200) -> str
        - if len(text) <= window_chars: returns text unchanged
        - else: returns the contiguous substring of length window_chars
          centred on the region densest in (case-insensitive) term
          occurrences; ties resolved to the earliest such region
        - the return value is an exact substring of the input

Phase 2 acceptance criterion (the spike's 17/17, made mechanical):
    For every answerable ground-truth question, querying
    "<metric> <period>" filtered to the question's document must yield,
    within the TOP 5 fused hits, at least one hit whose page is in the
    expected page set AND whose keyword-dense window contains the
    expected value. This encodes both the retrieval target and the
    GHG-truncation lesson (a value retrieved but cropped out of the
    window is a miss).
"""

import json
import pathlib

import pytest

from retrieval.search import expand_query, search
from retrieval.windows import best_window

GT = json.loads(
    (pathlib.Path(__file__).parent / "ground_truth.json").read_text()
)
ANSWERABLE = [q for q in GT["questions"] if q["expected"] is not None]
TRAPS = [q for q in GT["questions"] if q["expected"] is None]

TOP_K = 5


def _query(q: dict) -> str:
    return f"{q['metric']} {q['period']}"


def _contains_value(text: str, value: str) -> bool:
    return value in text or value.replace(",", "") in text


# ------------------------------------------------------- windowing unit


def test_short_text_returned_whole():
    text = "Segment EBITDA was 4,080 crore this quarter."
    assert best_window(text, ["ebitda"]) == text


def test_window_is_exact_substring_of_input():
    text = ("aluminium production commentary. " * 200) + "GHG intensity 19.20 tCO2e."
    win = best_window(text, expand_query("GHG intensity"), window_chars=800)
    assert len(win) <= 800
    assert win in text


def test_value_at_document_tail_survives_windowing():
    # The GHG lesson: naive head-truncation cropped the value out.
    filler = "board of directors governance remuneration policy. " * 300
    text = filler + "Specific GHG intensity for aluminium stood at 19.20 in FY26."
    win = best_window(text, expand_query("GHG intensity aluminium"), window_chars=600)
    assert "19.20" in win


def test_densest_region_wins_over_first_mention():
    sparse = "EBITDA is discussed later. " + ("unrelated filler text. " * 150)
    dense = (
        "EBITDA table: Segment EBITDA 4,080; EBITDA margin; "
        "Upstream EBITDA per tonne 1,467."
    )
    text = sparse + dense + (" trailing notes." * 50)
    win = best_window(text, expand_query("EBITDA per tonne"), window_chars=400)
    assert "1,467" in win


# --------------------------------------------- ground truth: 17/17


@pytest.mark.parametrize("q", ANSWERABLE, ids=[q["id"] for q in ANSWERABLE])
def test_ground_truth_page_and_window(indexed_db, ground_truth, q):
    filename = ground_truth["documents"][q["doc"]]
    hits = search(indexed_db, _query(q), k=TOP_K, document=filename)
    assert hits, f"{q['id']}: no hits at all"

    expected_pages = set(q["expected"]["pages"])
    value = q["expected"]["value"]
    terms = expand_query(_query(q))

    qualifying = [
        h
        for h in hits
        if h.page_number in expected_pages
        and _contains_value(best_window(h.text, terms), value)
    ]
    assert qualifying, (
        f"{q['id']}: no top-{TOP_K} hit on pages {sorted(expected_pages)} "
        f"with value {value!r} inside its window. "
        f"Got pages {[h.page_number for h in hits]}"
    )


def test_all_seventeen_pass_as_a_set(indexed_db, ground_truth):
    """Aggregate restatement of the acceptance bar: 17/17, no partial credit."""
    misses = []
    for q in ANSWERABLE:
        filename = ground_truth["documents"][q["doc"]]
        hits = search(indexed_db, _query(q), k=TOP_K, document=filename)
        expected_pages = set(q["expected"]["pages"])
        value = q["expected"]["value"]
        terms = expand_query(_query(q))
        ok = any(
            h.page_number in expected_pages
            and _contains_value(best_window(h.text, terms), value)
            for h in hits
        )
        if not ok:
            misses.append(q["id"])
    assert not misses, f"retrieval misses ({len(misses)}/17): {misses}"


@pytest.mark.parametrize("q", TRAPS, ids=[q["id"] for q in TRAPS])
def test_trap_questions_retrieve_without_error(indexed_db, ground_truth, q):
    filename = ground_truth["documents"][q["doc"]]
    hits = search(indexed_db, _query(q), k=TOP_K, document=filename)
    assert isinstance(hits, list)
