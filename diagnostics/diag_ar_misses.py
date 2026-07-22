"""
diag_ar_misses.py — ARCHITECT-OWNED diagnostic for the two AR ground-truth
retrieval misses. Read-only against ingest data; builds its own scratch DB
(diag.db in the repo root) on first run, reuses it after.

Run from the repo root:  .venv/bin/python diag_ar_misses.py
First run ~3-4 min (ingest + embeddings), then seconds.
"""

import sqlite3
from pathlib import Path

from ingest.pipeline import ingest_folder
from retrieval.index import build_index
from retrieval.search import expand_query, keyword_search, search, vector_search
from retrieval.windows import best_window

REPO = Path(__file__).resolve().parent
DB = REPO / "diag.db"
DOCS = REPO / "docs"

CASES = [
    {
        "id": "ghg_intensity_fy26",
        "query": "Aluminium-specific GHG intensity FY26 (full year)",
        "doc": "AR-FY26.pdf",
        "page": 45,
        "value": "19.20",
    },
    {
        "id": "novelis_ebitda_per_tonne_fy26_ar",
        "query": "Novelis EBITDA per tonne FY26 (full year)",
        "doc": "AR-FY26.pdf",
        "page": 44,
        "value": "462",
    },
]


def contains(text: str, value: str) -> bool:
    return value in text or value.replace(",", "") in text


def rank_of(hits, page):
    for i, h in enumerate(hits):
        if h.page_number == page:
            return i, h
    return None, None


def main():
    if not DB.exists():
        print(f"[setup] ingesting {DOCS} into {DB} ...")
        ingest_folder(DOCS, DB)
    print("[setup] building/checking index ...")
    stats = build_index(DB)
    print(f"[setup] snippets={stats.snippets_total} fts={stats.fts_rows} "
          f"vec={stats.vec_rows} dim={stats.embedding_dim}\n")

    con = sqlite3.connect(DB)
    try:
        for c in CASES:
            print("=" * 72)
            print(f"CASE {c['id']}  |  expected p{c['page']}  value {c['value']!r}")
            print(f"QUERY: {c['query']}")
            terms = expand_query(c["query"])
            print(f"TERMS: {terms}\n")

            # --- 1. Ground truth page content sanity -------------------
            row = con.execute(
                "SELECT s.text, s.table_json FROM snippets s "
                "JOIN documents d ON d.id = s.doc_id "
                "WHERE d.filename = ? AND s.page = ?",
                (c["doc"], c["page"]),
            ).fetchone()
            if row is None:
                print("!! expected page has NO snippet row — parse/page mismatch\n")
                continue
            text, table_json = row
            has_table = bool(table_json and table_json not in ("", "[]", "null"))
            win = best_window(text, terms)
            print(f"[page {c['page']}] text_len={len(text)} has_table={has_table}")
            print(f"  value in full text:   {contains(text, c['value'])}")
            print(f"  value in text[:8000]: {contains(text[:8000], c['value'])} "
                  f"(embedding truncation zone)")
            print(f"  value in best_window: {contains(win, c['value'])}")
            print(f"  term hits in text: "
                  f"{ {t: text.lower().count(t) for t in terms} }")
            print(f"  --- best_window ({len(win)} chars) ---")
            print("  " + win.replace("\n", "\n  ")[:1400])
            print()

            # --- 2. Per-voter ranking ---------------------------------
            kw = keyword_search(DB, c["query"], k=500, document=c["doc"])
            vec = vector_search(DB, c["query"], k=500, document=c["doc"])
            fused = search(DB, c["query"], k=50, document=c["doc"])

            for name, hits in (("KEYWORD", kw), ("VECTOR", vec), ("FUSED", fused)):
                r, h = rank_of(hits, c["page"])
                where = f"rank {r}" if r is not None else f"NOT in top {len(hits)}"
                print(f"[{name:7s}] expected page -> {where}   "
                      f"(candidates returned: {len(hits)})")

            print("\n  top-12 per voter (rank: page score table)")
            for name, hits in (("KEYWORD", kw), ("VECTOR", vec), ("FUSED", fused)):
                line = ", ".join(
                    f"{i}:p{h.page_number}"
                    f"{'T' if h.has_table else ''}"
                    for i, h in enumerate(hits[:12])
                )
                print(f"  {name:7s}: {line}")
            print()
    finally:
        con.close()


if __name__ == "__main__":
    main()
