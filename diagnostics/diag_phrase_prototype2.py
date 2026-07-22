"""
diag_phrase_prototype2.py — ARCHITECT-OWNED. Dry-runs RRF over 4 voters
(keyword, vector, window-density, phrase-bigrams) PLUS champion promotion:
each voter's rank-0 page is guaranteed a slot in the top-k, filling from
the tail so the RRF head order is untouched. No changes to retrieval/.

Run from repo root:  .venv/bin/python diag_phrase_prototype2.py
"""

import json
import re
from pathlib import Path

from retrieval.search import SearchHit, expand_query, keyword_search, vector_search
from retrieval.windows import best_window

DB = Path(__file__).resolve().parent / "diag.db"
GT = json.loads(
    (Path(__file__).resolve().parent / "tests/retrieval/ground_truth.json").read_text()
)

RRF_K = 60
TABLE_BOOST = 1.15
CANDIDATES_K = 200


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", s.lower()).split())


def _bigrams(query: str) -> list[str]:
    t = [x for x in _norm(query).split() if x]
    return [f"{a} {b}" for a, b in zip(t, t[1:])]


def _contains_value(text: str, value: str) -> bool:
    return value in text or value.replace(",", "") in text


def proposed_search(query: str, k: int, document: str) -> list[SearchHit]:
    kw = keyword_search(DB, query, k=CANDIDATES_K, document=document)
    vec = vector_search(DB, query, k=CANDIDATES_K, document=document)
    terms = expand_query(query)
    uniq = list(dict.fromkeys(terms))
    bigrams = _bigrams(query)

    candidates: dict[int, SearchHit] = {}
    kw_ranks, vec_ranks = {}, {}
    for r, h in enumerate(kw):
        candidates[h.snippet_id] = h
        kw_ranks[h.snippet_id] = r
    for r, h in enumerate(vec):
        candidates.setdefault(h.snippet_id, h)
        vec_ranks[h.snippet_id] = r

    def win_key(h: SearchHit):
        w = best_window(h.text, uniq).lower()
        return (sum(1 for t in uniq if t in w),
                sum(w.count(t) for t in uniq), -h.snippet_id)

    def phrase_key(h: SearchHit):
        nt = _norm(h.text)
        return (sum(1 for b in bigrams if b in nt),
                sum(nt.count(b) for b in bigrams), -h.snippet_id)

    win_sorted = sorted(candidates.values(), key=win_key, reverse=True)
    phr_sorted = sorted(candidates.values(), key=phrase_key, reverse=True)
    win_ranks = {h.snippet_id: r for r, h in enumerate(win_sorted)}
    phr_ranks = {h.snippet_id: r for r, h in enumerate(phr_sorted)}

    scored = []
    for sid, h in candidates.items():
        s = 0.0
        for ranks in (kw_ranks, vec_ranks, win_ranks, phr_ranks):
            if sid in ranks:
                s += 1.0 / (RRF_K + ranks[sid])
        if h.has_table:
            s *= TABLE_BOOST
        scored.append((h, s))
    scored.sort(key=lambda x: (-x[1], x[0].snippet_id))
    fused = [h for h, _ in scored]

    # Champion promotion: each voter's rank-0 page gets a top-k slot.
    # Fixed voter order for determinism: phrase, window, keyword, vector.
    champions = []
    for lst in (phr_sorted, win_sorted, kw, vec):
        if lst:
            c = lst[0]
            if all(c.snippet_id != x.snippet_id for x in champions):
                champions.append(c)

    top = fused[:k]
    present = {h.snippet_id for h in top}
    to_add = [c for c in champions if c.snippet_id not in present][: k]
    if to_add:
        top = top[: max(0, k - len(to_add))] + to_add
    return top


def main():
    assert DB.exists(), "diag.db missing — run diag_ar_misses.py first"
    answerable = [q for q in GT["questions"] if q["expected"] is not None]

    print("== GHG top-5 under proposed scorer ====================")
    q = next(x for x in answerable if x["id"] == "ghg_intensity_fy26")
    hits = proposed_search(f"{q['metric']} {q['period']}", 5, "AR-FY26.pdf")
    print("  ", [(i, h.page_number, "T" if h.has_table else "-")
                 for i, h in enumerate(hits)])
    print()

    print("== Decision-14 guards (must be OK) ====================")
    for gq, doc, val in (
        ("Aluminium Upstream EBITDA per tonne Q4 FY26", "ER-May26.pdf", "1,756"),
        ("Novelis EBITDA per tonne Q4 FY26", "ER-May26.pdf", "544"),
    ):
        hits = proposed_search(gq, 10, doc)
        bearing = [h for h in hits if _contains_value(h.text, val)]
        ok = bool(bearing) and bearing[0].has_table
        print(f"  {val}: {'OK' if ok else 'FAIL'}")
    print()

    print("== Full ground truth, proposed scorer =================")
    for topk in (5, 3):
        misses = []
        for q in answerable:
            fn = GT["documents"][q["doc"]]
            query = f"{q['metric']} {q['period']}"
            hits = proposed_search(query, topk, fn)
            terms = expand_query(query)
            ok = any(
                h.page_number in set(q["expected"]["pages"])
                and _contains_value(best_window(h.text, terms), q["expected"]["value"])
                for h in hits
            )
            if not ok:
                misses.append(q["id"])
        verdict = "ALL SEVENTEEN PASS" if not misses else f"misses: {misses}"
        print(f"  k={topk}: {len(answerable) - len(misses)}/17 — {verdict}")


if __name__ == "__main__":
    main()
