"""
Gate 2B — retrieval/search.py acceptance tests.

ARCHITECT-OWNED. Agents must never modify this file.

Contract under test (Packet 2B):
    SearchHit (frozen dataclass): snippet_id, document_id, filename,
        page_number, score, has_table, text
    expand_query(query) -> list[str]      sanitized lowercase terms,
                                          unit variants appended
    keyword_search(db_path, query, k=50) -> list[SearchHit]
    vector_search(db_path, query, k=50, ...) -> list[SearchHit]
    search(db_path, query, *, k=10, document=None) -> list[SearchHit]
        RRF fusion + constant table-page bonus; fully deterministic.
"""

from retrieval.search import expand_query, keyword_search, search, vector_search


def _contains_value(text: str, value: str) -> bool:
    return value in text or value.replace(",", "") in text


# ---------------------------------------------------------------- basics


def test_keyword_search_returns_ranked_hits(indexed_db):
    hits = keyword_search(indexed_db, "EBITDA per tonne", k=10)
    assert hits, "keyword search returned nothing for a known corpus phrase"
    scores = [h.score for h in hits]
    assert scores == sorted(scores, reverse=True)
    for h in hits:
        assert h.page_number >= 1
        assert isinstance(h.has_table, bool)
        assert h.text.strip()


def test_vector_search_returns_hits(indexed_db):
    hits = vector_search(indexed_db, "greenhouse gas emissions intensity", k=10)
    assert len(hits) == 10
    assert all(h.page_number >= 1 for h in hits)


def test_fused_search_is_deterministic(indexed_db):
    q = "Novelis EBITDA per tonne Q4 FY26"
    first = [(h.snippet_id, h.score) for h in search(indexed_db, q, k=10)]
    second = [(h.snippet_id, h.score) for h in search(indexed_db, q, k=10)]
    assert first == second


def test_document_filter_restricts_results(indexed_db):
    hits = search(indexed_db, "EBITDA", k=10, document="ER-Aug25.pdf")
    assert hits
    assert all(h.filename == "ER-Aug25.pdf" for h in hits)


def test_query_sanitization_survives_punctuation(indexed_db):
    # "FY26 (full year)" — parentheses and slashes must not break FTS5.
    hits = search(indexed_db, "Profit/ (Loss) After Tax FY26 (full year)", k=5)
    assert hits


# ------------------------------------------------- unit-variant expansion


def test_expand_query_covers_ton_tonne_drift():
    terms = expand_query("EBITDA per ton")
    assert "tonne" in terms and "ton" in terms
    terms = expand_query("EBITDA per tonne")
    assert "ton" in terms and "tonne" in terms


def test_ton_query_finds_tonne_document(indexed_db):
    # ER-May26 prints "EBITDA/tonne"; the query says "ton".
    hits = search(
        indexed_db, "Novelis EBITDA per ton Q4", k=5, document="ER-May26.pdf"
    )
    assert any(_contains_value(h.text, "544") for h in hits)


def test_tonne_query_finds_ton_document(indexed_db):
    # ER-Aug25 prints "EBITDA/ton"; the query says "tonne".
    hits = search(
        indexed_db, "Novelis EBITDA per tonne Q1", k=5, document="ER-Aug25.pdf"
    )
    assert any(_contains_value(h.text, "432") for h in hits)


# -------------------------------------- the $1,756 lesson (Decision 14)


def test_table_page_outranks_narrative_upstream_1756(indexed_db):
    hits = search(
        indexed_db,
        "Aluminium Upstream EBITDA per tonne Q4 FY26",
        k=10,
        document="ER-May26.pdf",
    )
    bearing = [h for h in hits if _contains_value(h.text, "1,756")]
    assert bearing, "no top-10 hit contains the target value 1,756"
    assert bearing[0].has_table, (
        "highest-ranked value-bearing hit is a narrative page; "
        "table pages must outrank narrative restatements (Decision 14)"
    )


def test_table_page_outranks_narrative_novelis_544(indexed_db):
    hits = search(
        indexed_db,
        "Novelis EBITDA per tonne Q4 FY26",
        k=10,
        document="ER-May26.pdf",
    )
    bearing = [h for h in hits if _contains_value(h.text, "544")]
    assert bearing, "no top-10 hit contains the target value 544"
    assert bearing[0].has_table


# ------------------------------------------------------------- traps


def test_trap_queries_do_not_crash(indexed_db):
    # Retrieval WILL return pages for trap queries (the bait genuinely
    # exists in print). That is correct behaviour here: rejecting the
    # bait is the verify gate's job (Phase 3), not retrieval's.
    for query, doc in [
        ("Cost of production per tonne of aluminium Q1 FY26", "ER-Aug25.pdf"),
        ("Cost of production per tonne of aluminium FY26", "AR-FY26.pdf"),
    ]:
        hits = search(indexed_db, query, k=5, document=doc)
        assert isinstance(hits, list)
