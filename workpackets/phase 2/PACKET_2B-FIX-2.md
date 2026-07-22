# Packet 2B-FIX-2 — Phrase voter + champion promotion (validated by dry-run)

## Evidence
diag_phrase_prototype2.py (19 Jul 2026) executed this exact scorer against
the full ground truth on the real corpus: **17/17 at k=5 AND k=3** (spike
parity), both Decision-14 guards OK. This packet transplants the validated
prototype into production verbatim. Zero design freedom: any deviation from
the code below invalidates the dry-run evidence.

## Scope: `retrieval/search.py` ONLY.
Prerequisite state: Packet 2B-FIX already applied (best_window import,
TABLE_BOOST, CANDIDATES_K present).

### Edit 1 — add two module-level helpers (place after `expand_query`)
```python
def _norm(s: str) -> str:
    """Lowercase, punctuation->space, collapsed whitespace (phrase matching)."""
    return " ".join(re.sub(r"[^\w\s]", " ", s.lower()).split())


def _bigrams(query: str) -> list[str]:
    """Consecutive word pairs of the sanitized query (no unit variants)."""
    t = [x for x in _norm(query).split() if x]
    return [f"{a} {b}" for a, b in zip(t, t[1:])]
```

### Edit 2 — replace the entire body of `search()` with:
```python
def search(
    db_path: Path,
    query: str,
    *,
    k: int = 10,
    document: str | None = None,
) -> list[SearchHit]:
    """RRF over four voters (FTS5 keyword, vector, window term-density,
    phrase-bigram evidence) with multiplicative table boost, plus champion
    promotion: each voter's rank-0 page is guaranteed a top-k slot, filled
    from the tail so the RRF head order is preserved. Deterministic."""
    kw_hits = keyword_search(db_path, query, k=CANDIDATES_K, document=document)
    vec_hits = vector_search(db_path, query, k=CANDIDATES_K, document=document)
    terms = expand_query(query)
    unique_terms = list(dict.fromkeys(terms))
    bigrams = _bigrams(query)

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

    def _win_key(hit: SearchHit) -> tuple[int, int, int]:
        win = best_window(hit.text, unique_terms).lower()
        coverage = sum(1 for t in unique_terms if t in win)
        occurrences = sum(win.count(t) for t in unique_terms)
        return (coverage, occurrences, -hit.snippet_id)

    def _phrase_key(hit: SearchHit) -> tuple[int, int, int]:
        nt = _norm(hit.text)
        coverage = sum(1 for b in bigrams if b in nt)
        occurrences = sum(nt.count(b) for b in bigrams)
        return (coverage, occurrences, -hit.snippet_id)

    win_sorted = sorted(candidates.values(), key=_win_key, reverse=True)
    phr_sorted = sorted(candidates.values(), key=_phrase_key, reverse=True)
    win_ranks = {h.snippet_id: r for r, h in enumerate(win_sorted)}
    phr_ranks = {h.snippet_id: r for r, h in enumerate(phr_sorted)}

    scored: list[tuple[SearchHit, float]] = []
    for s_id, hit in candidates.items():
        score = 0.0
        for ranks in (kw_ranks, vec_ranks, win_ranks, phr_ranks):
            if s_id in ranks:
                score += 1.0 / (RRF_K + ranks[s_id])
        if hit.has_table:
            score *= TABLE_BOOST
        scored.append((hit, score))

    scored.sort(key=lambda x: (-x[1], x[0].snippet_id))
    fused = [
        SearchHit(
            snippet_id=h.snippet_id,
            document_id=h.document_id,
            filename=h.filename,
            page_number=h.page_number,
            score=score,
            has_table=h.has_table,
            text=h.text,
        )
        for h, score in scored
    ]

    # Champion promotion. Fixed voter order for determinism:
    # phrase, window, keyword, vector.
    champions: list[SearchHit] = []
    for lst in (phr_sorted, win_sorted, kw_hits, vec_hits):
        if lst:
            c = lst[0]
            if all(c.snippet_id != x.snippet_id for x in champions):
                champions.append(c)

    top = fused[:k]
    present = {h.snippet_id for h in top}
    to_add = [c for c in champions if c.snippet_id not in present][:k]
    if to_add:
        top = top[: max(0, k - len(to_add))] + to_add
    return top
```

(`import re` is already present at the top of search.py; verify, add if not.)

## Out of scope
Everything else. No changes to keyword_search, vector_search, expand_query,
index.py, windows.py, cli.py, tests/, ingest/, ground truth. No
special-casing of ground-truth ids, pages, or values.

## Gate
1. `pytest tests/retrieval/ -v` — expect 40/40.
2. Then, once: `pytest tests/ -v` — expect 109/109.
Paste both outputs. If gate 1 is not 40/40, halt and report — do not iterate.
