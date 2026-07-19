# Packet 2B-FIX — Fusion ranking: window-density voter, boost rescale, deeper pull

## Evidence (diag_ar_misses.py + diag_value_pages.py, 19 Jul 2026)
1. Additive `TABLE_BONUS = 1/60` exceeds most rank-score differences, so in
   the 460-page AR every table page in either candidate list outranks any
   narrative-only page (GHG fused top-12 was 100% table pages). The bonus
   must scale with base relevance, not flatten it.
2. Top-50 candidate pull zeroes a voter for pages ranked 51+ there
   (p44 vec rank 143, p45 vec rank 68, p282 outside vec top-50 despite
   keyword rank 3).
3. PHASE_PLAN scoped keyword-dense windowing as part of *merged ranking*
   (the spike's design); Packet 2C wired it as presentation only — an
   architect spec gap. Window density becomes a third RRF voter.

## Scope: `retrieval/search.py` ONLY. No other file changes.

### Edit 1 — imports (top of file)
Add:
```python
from retrieval.windows import best_window
```

### Edit 2 — constants
Replace:
```python
TABLE_BONUS = 1.0 / RRF_K   # equivalent to a rank-0 vote from a third voter
```
with:
```python
TABLE_BOOST = 1.15   # multiplicative: table pages win against comparable
                     # narrative pages, but cannot leapfrog far more
                     # relevant ones (Decision 14, rescaled for large docs)
CANDIDATES_K = 200   # per-voter candidate pull depth for fusion
```

### Edit 3 — replace the body of `search()` entirely with:
```python
def search(
    db_path: Path,
    query: str,
    *,
    k: int = 10,
    document: str | None = None,
) -> list[SearchHit]:
    """RRF over three voters (FTS5 keyword, vector, window term-density)
    with a multiplicative table-page boost. Fully deterministic."""
    kw_hits = keyword_search(db_path, query, k=CANDIDATES_K, document=document)
    vec_hits = vector_search(db_path, query, k=CANDIDATES_K, document=document)
    terms = expand_query(query)
    unique_terms = list(dict.fromkeys(terms))

    candidates: dict[int, SearchHit] = {}
    kw_ranks: dict[int, int] = {}
    for rank, hit in enumerate(kw_hits):
        candidates[hit.snippet_id] = hit
        kw_ranks[hit.snippet_id] = rank

    vec_ranks: dict[int, int] = {}
    for rank, hit in enumerate(vec_hits):
        if hit.snippet_id not in candidates:
            candidates[hit.snippet_id] = hit
        vec_ranks[hit.snippet_id] = rank

    # Third voter: keyword density of each candidate's best window.
    # Primary key = distinct query terms covered by the window,
    # secondary = total term occurrences, final tie-break = snippet_id ASC.
    def _win_key(hit: SearchHit) -> tuple[int, int, int]:
        win = best_window(hit.text, unique_terms).lower()
        coverage = sum(1 for t in unique_terms if t in win)
        occurrences = sum(win.count(t) for t in unique_terms)
        return (coverage, occurrences, -hit.snippet_id)

    win_sorted = sorted(candidates.values(), key=_win_key, reverse=True)
    win_ranks = {h.snippet_id: r for r, h in enumerate(win_sorted)}

    scored: list[tuple[SearchHit, float]] = []
    for s_id, hit in candidates.items():
        score = 0.0
        for ranks in (kw_ranks, vec_ranks, win_ranks):
            if s_id in ranks:
                score += 1.0 / (RRF_K + ranks[s_id])
        if hit.has_table:
            score *= TABLE_BOOST
        scored.append((hit, score))

    scored.sort(key=lambda x: (-x[1], x[0].snippet_id))

    return [
        SearchHit(
            snippet_id=h.snippet_id,
            document_id=h.document_id,
            filename=h.filename,
            page_number=h.page_number,
            score=score,
            has_table=h.has_table,
            text=h.text,
        )
        for h, score in scored[:k]
    ]
```

## Out of scope
- `keyword_search`, `vector_search`, `expand_query`, `index.py`,
  `windows.py`, `cli.py`, `tests/`, `ingest/`: untouched.
- No special-casing of any ground-truth ids, pages, or values.

## Contract amendment (recorded)
Supersedes Packet 2B items 4 (bonus) and adds the third voter; the
SearchHit dataclass and all public signatures are unchanged.

## Gate
`pytest tests/retrieval/ -v` with the AMENDED tests/retrieval/ground_truth.json
(sha256 8934b747…, supplied alongside this packet). The 2B ordering tests
(test_table_page_outranks_narrative_upstream_1756 / _novelis_544) are the
regression guard on Decision 14 and MUST stay green — if they break, the
change is wrong, not the tests.
