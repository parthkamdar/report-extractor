"""
diag_phrase_prototype.py — ARCHITECT-OWNED. Dry-runs a PROPOSED ranking
change (4th RRF voter: query-bigram phrase evidence) against the full
ground truth WITHOUT modifying retrieval/. Ship the change only if this
prints ALL SEVENTEEN PASS and both Decision-14 guards OK.

Run from repo root (needs existing diag.db):
    .venv/bin/python diag_phrase_prototype.py
"""

import json
import re
from pathlib import Path

from retrieval.search import (
    SearchHit,
    expand_query,
    keyword_search,
    vector_search,
)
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


def _original_terms(query: str) -> list[str]:
    return [t for t in _norm(query).split() if t]


def _bigrams(query: str) -> list[str]:
    t = _original_terms(query)
    return [f"{a} {b}" for a, b in zip(t, t[1:])]


def _contains_value(text: str, value: str) -> bool:
    return value in text or value.replace(",", "") in text


def proposed_search(query: str, k: int, document: str):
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
        cov = sum(1 for t in uniq if t in w)
        occ = sum(w.count(t) for t in uniq)
        return (cov, occ, -h.snippet_id)

    def phrase_key(h: SearchHit):
        nt = _norm(h.text)
        cov = sum(1 for b in bigrams if b in nt)
        occ = sum(nt.count(b) for b in bigrams)
        return (cov, occ, -h.snippet_id)

    win_ranks = {
        h.snippet_id: r
        for r, h in enumerate(
            sorted(candidates.values(), key=win_key, reverse=True)
        )
    }
    phr_ranks = {
        h.snippet_id: r
        for r, h in enumerate(
            sorted(candidates.values(), key=phrase_key, reverse=True)
        )
    }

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
    debug = {"kw": kw_ranks, "vec": vec_ranks, "win": win_ranks, "phr": phr_ranks}
    return [h for h, _ in scored[:k]], debug


def main():
    assert DB.exists(), "diag.db missing — run diag_ar_misses.py first"
    answerable = [q for q in GT["questions"] if q["expected"] is not None]

    print("== GHG detail =========================================")
    q = next(x for x in answerable if x["id"] == "ghg_intensity_fy26")
    query = f"{q['metric']} {q['period']}"
    hits, dbg = proposed_search(query, k=10, document="AR-FY26.pdf")
    sid_by_page = {}
    for h in hits:
        sid_by_page[h.page_number] = h.snippet_id
    print("proposed top-10:",
          [(i, h.page_number, "T" if h.has_table else "-") for i, h in enumerate(hits)])
    # voter ranks for the two target pages (need their snippet ids from any leg)
    all_hits = {h.snippet_id: h for h in keyword_search(DB, query, k=460, document="AR-FY26.pdf")}
    for h in vector_search(DB, query, k=460, document="AR-FY26.pdf"):
        all_hits.setdefault(h.snippet_id, h)
    for page in (45, 282):
        sids = [sid for sid, h in all_hits.items() if h.page_number == page]
        for sid in sids:
            print(f"  p{page}: kw={dbg['kw'].get(sid)} vec={dbg['vec'].get(sid)} "
                  f"win={dbg['win'].get(sid)} phrase={dbg['phr'].get(sid)}")
    print()

    print("== Decision-14 guards (must be OK) ====================")
    for gq, doc, val in (
        ("Aluminium Upstream EBITDA per tonne Q4 FY26", "ER-May26.pdf", "1,756"),
        ("Novelis EBITDA per tonne Q4 FY26", "ER-May26.pdf", "544"),
    ):
        hits, _ = proposed_search(gq, k=10, document=doc)
        bearing = [h for h in hits if _contains_value(h.text, val)]
        ok = bool(bearing) and bearing[0].has_table
        print(f"  {val}: {'OK' if ok else 'FAIL'}")
    print()

    print("== Full ground truth under proposed scorer ============")
    for topk in (5, 3):
        misses = []
        for q in answerable:
            fn = GT["documents"][q["doc"]]
            query = f"{q['metric']} {q['period']}"
            hits, _ = proposed_search(query, k=topk, document=fn)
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
