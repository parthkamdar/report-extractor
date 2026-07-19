"""
diag_value_pages.py — ARCHITECT-OWNED. Answers one question: which AR-FY26
pages actually print the two target values, with what surrounding context?
Read-only against the existing diag.db. Run from repo root:

    .venv/bin/python diag_value_pages.py
"""

import re
import sqlite3
from pathlib import Path

from retrieval.search import search

DB = Path(__file__).resolve().parent / "diag.db"

CASES = [
    {
        "id": "ghg_intensity_fy26",
        "query": "Aluminium-specific GHG intensity FY26 (full year)",
        # 19.20 not followed by another digit (blocks 19.201 etc.)
        "pattern": re.compile(r"19\.20(?!\d)"),
        "label": "19.20",
    },
    {
        "id": "novelis_ebitda_per_tonne_fy26_ar",
        "query": "Novelis EBITDA per tonne FY26 (full year)",
        # 462 not part of a longer number: no digit/comma/dot on either side
        # (blocks 4620, 1,462, 462.5, 3462)
        "pattern": re.compile(r"(?<![\d.,])462(?![\d.,])"),
        "label": "462",
    },
]

CTX = 110  # chars of context either side of each match


def main():
    assert DB.exists(), "diag.db not found — run diag_ar_misses.py first"
    con = sqlite3.connect(DB)
    try:
        for c in CASES:
            print("=" * 72)
            print(f"CASE {c['id']}  |  scanning AR-FY26 for {c['label']!r}")

            fused = search(DB, c["query"], k=5, document="AR-FY26.pdf")
            top5 = {h.page_number for h in fused}
            print(f"current fused top-5 pages: "
                  f"{[(h.page_number, 'T' if h.has_table else '-') for h in fused]}\n")

            rows = con.execute(
                "SELECT s.page, s.text, s.table_json FROM snippets s "
                "JOIN documents d ON d.id = s.doc_id "
                "WHERE d.filename = 'AR-FY26.pdf' ORDER BY s.page"
            ).fetchall()

            found_pages = []
            for page, text, table_json in rows:
                matches = list(c["pattern"].finditer(text))
                if not matches:
                    continue
                has_table = bool(
                    table_json and table_json not in ("", "[]", "null")
                )
                found_pages.append(page)
                marker = " <-- IN CURRENT TOP-5" if page in top5 else ""
                print(f"[page {page}] matches={len(matches)} "
                      f"has_table={has_table}{marker}")
                for m in matches[:3]:
                    a, b = max(0, m.start() - CTX), min(len(text), m.end() + CTX)
                    ctx = " ".join(text[a:b].split())
                    print(f"    ...{ctx}...")
                print()

            overlap = sorted(set(found_pages) & top5)
            print(f"SUMMARY {c['id']}: value-bearing pages = {found_pages}; "
                  f"overlap with current top-5 = {overlap}\n")
    finally:
        con.close()


if __name__ == "__main__":
    main()
