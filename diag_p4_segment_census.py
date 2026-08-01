"""diag_p4_segment_census.py — Phase-4 pre-flight (Decision 23/32). Read-only.

Question it answers: for the 7-metric Phase-4 grid, how often does ONE printed
row-label match numeric cells across DIFFERENT segments (the same-label-cross-
segment hazard — thread 5 / Decisions 33/37)? The output is a structured dump the
architect reads by eye to decide whether Phase 4 needs an explicit segment
mechanism, or can carry segment honestly by flag-on-disagree (verify-all-then-
resolve). It is NOT a pass/fail gate.

Decision-32 compliance:
  (a) value self-check: proves the scanner re-finds the four Phase-3-pinned
      printed values before any census line is trusted.
  (b) INCONCLUSIVE, never "no collision", for a metric whose variants match
      nothing — absence of a match is not evidence of absence of collision.
  (c) dumps corpus structure (doc/snippet/table counts, filenames) first.
  (d) matching uses the SHIPPED verify.py functions (labels_match for rows,
      find_in_tables for the value self-check) — no re-implemented matcher.

No model, no retrieval, no seed loader, no network. Reads an existing corpus.db;
if none is found it re-ingests ./docs into a temp db (same as diag_fix2_headers).

Usage:
    python diag_p4_segment_census.py [path/to/corpus.db]

Run from a clean terminal in the repo root.
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

from extract.verify import (
    tables_from_json,
    find_in_tables,
    labels_match,
    Table,
)

# Row-label variants per metric, as PRINTED forms authored from the documents,
# NOT from ground_truth (Decision 36). Deliberately broad for EBITDA: the census
# exists precisely to surface that "EBITDA" alone spans upstream / downstream /
# copper / consolidated with different values.
METRICS = {
    "upstream_ebitda":             ["EBITDA"],
    "downstream_ebitda":           ["EBITDA"],
    "aluminium_production":        ["Aluminium Metal", "Metal Production", "Production"],
    "upstream_ebitda_per_tonne":   ["EBITDA/tonne", "EBITDA per tonne"],
    "downstream_ebitda_per_tonne": ["EBITDA/tonne", "EBITDA per tonne"],
    "operating_cash_flow":         ["Cash flow from operations", "Operating cash",
                                    "Cash generated from operations",
                                    "Net cash from operating"],
    "capex":                       ["Capex", "Capital expenditure",
                                    "Additions to property"],
}

# Phase-3-pinned printed values — the scanner MUST re-find these or it is broken.
PINNED = ["544", "1,756", "462", "229"]


def load_table_rows(db_path):
    con = sqlite3.connect(db_path)
    rows = con.execute(
        "SELECT d.filename, s.page, s.table_json FROM snippets s"
        " JOIN documents d ON s.doc_id = d.id"
        " WHERE s.table_json IS NOT NULL AND s.table_json != ''"
    ).fetchall()
    n_snip = con.execute("SELECT COUNT(*) FROM snippets").fetchone()[0]
    n_doc = con.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    con.close()
    return rows, n_snip, n_doc


def nearest_segment_cue(table: Table, row_index: int) -> str:
    """Heuristic only: the nearest row above whose first cell is non-empty and
    whose remaining cells are all blank — i.e. a spanning segment/section header.
    Returns '?' if none. This is a reading aid for the architect, not a matcher."""
    for r in range(row_index - 1, -1, -1):
        row = table.rows[r]
        if not row:
            continue
        first = row[0].strip()
        rest_blank = all(c.strip() == "" for c in row[1:])
        if first and rest_blank:
            return first
    return "?"


def main():
    db_arg = sys.argv[1] if len(sys.argv) > 1 else "corpus.db"
    db_path = db_arg
    if not Path(db_arg).exists():
        from ingest.pipeline import ingest_folder  # lazy: only on fallback
        tmp = Path(tempfile.mkdtemp()) / "diag.db"
        print(f"[setup] no db at {db_arg!r}; re-ingesting ./docs -> {tmp}")
        ingest_folder("docs", str(tmp))
        db_path = str(tmp)

    rows, n_snip, n_doc = load_table_rows(db_path)

    # --- (c) dump the structure being measured -----------------------------
    print(f"[corpus] db={db_path}")
    print(f"[corpus] documents={n_doc}  snippets={n_snip}  "
          f"snippets_with_tables={len(rows)}")
    filenames = sorted({fn for fn, _, _ in rows})
    print(f"[corpus] files_with_tables: {filenames}")

    # Parse every table once, tagged with (filename, page).
    parsed = [(fn, page, tables_from_json(tj)) for fn, page, tj in rows]

    # --- (a) value self-check ----------------------------------------------
    print("\n[self-check] locating Phase-3-pinned printed values (via shipped "
          "find_in_tables):")
    ok = True
    for pv in PINNED:
        hits = sum(len(find_in_tables(pv, tables)) for _, _, tables in parsed)
        status = "ok" if hits > 0 else "MISSING"
        if hits == 0:
            ok = False
        print(f"    {pv!r}: {hits} table-cell hit(s)  {status}")
    if not ok:
        print("[self-check] FAILED — scanner cannot see pinned values; the census "
              "below is NOT trustworthy. Fix the harness, not the corpus.")
    else:
        print("[self-check] passed — scanner reaches all pinned values.")

    # --- census: row-label-driven, exact-position cells --------------------
    # (exact-position pairing only; the vacant-header compaction path in
    # find_in_tables is intentionally not reproduced here — for a by-eye census
    # a compacted cell would just print col='' anyway. Noted, not hidden.)
    for metric, variants in METRICS.items():
        print(f"\n=== {metric}   variants={variants}")
        seen_any = False
        for fn, page, tables in parsed:
            for t_idx, table in enumerate(tables):
                headers = table.headers
                for r_idx, row in enumerate(table.rows):
                    if not row:
                        continue
                    row_label = row[0]
                    if not any(labels_match(v, row_label) for v in variants):
                        continue
                    for c_idx in range(1, len(row)):
                        cell = row[c_idx]
                        if not any(ch.isdigit() for ch in cell):
                            continue
                        seen_any = True
                        col_header = headers[c_idx] if c_idx < len(headers) else ""
                        cue = nearest_segment_cue(table, r_idx)
                        print(f"    {fn} p{page} t{t_idx}: "
                              f"seg~{cue!r} row={row_label!r} "
                              f"col={col_header!r} value={cell!r}")
        if not seen_any:
            print("    INCONCLUSIVE — no numeric cell in any row matching these "
                  "variants (wording may be off, or the metric is narrative / "
                  "annual-only and won't show in these table cells)")

    print("\n[done] read-only; no state written.")


if __name__ == "__main__":
    main()
