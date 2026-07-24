#!/usr/bin/env python3
"""
proto_fix2c.py — ARCHITECT-OWNED PROTOTYPE, v3. Decision 23 instrument.
Supersedes proto_fix2b.py. NOT pipeline code. Run from repo root:

    PYTHONPATH=. .venv/bin/python proto_fix2c.py

What v2 measured (and what changed because of it)
-------------------------------------------------
v2's Stage 1 showed the real ER layout: the offset is LABEL-INCLUSIVE.
On ER-May26 p4 table[0] the non-empty headers sit at 1,4,7,10,13,16 and the
non-empty row cells at 0,3,6,9,12,15 — the entire row, label included, is
shifted one column left. So column 0 is load-bearing for these tables, and

    variant B (guard over headers[1:] / row[1:]) is REFUTED:
    it fails closed on the offset layout and loses 544, 462 and 907.

Also measured: under the shipped guard every wrong-quarter trap held. D1's
harm case is real as a table SHAPE but does not occur in this corpus, so it
cannot be measured here — it is asserted synthetically in STAGE 4.

New candidate rule under test — variant C, "vacant header"
----------------------------------------------------------
Keep the shipped count guard, and additionally allow a compacted pair ONLY
for a cell whose exact-position header is empty.

Rationale to be tested, not assumed:
  * offset/misaligned repairs survive — every repaired cell measured in v2
    (544@c9, 462@c15, 907@c9, 8,673@c2, 11.69@c4) sits under an EMPTY
    exact-position header;
  * D1's harm case dies — there 544 sits at c1 under a NON-empty header
    ('Q4 FY26'), so it can never be re-offered under a different one;
  * D2 dissolves — compaction only speaks where exact position is silent,
    so no cell is ever offered under two headers, and coexist/supersede
    become the same thing.

If STAGE 2 shows C losing any accept, or STAGE 4 shows C admitting a shifted
pairing, C is dead and I re-spec.
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

from extract.verify import values_equivalent

DOCS_DIR = Path("docs")
DB_PATH = Path(".proto_fix2.db")

PAGES = [
    ("ER-May26.pdf", 3),
    ("ER-May26.pdf", 4),
    ("ER-May26.pdf", 5),
    ("ER-Aug25.pdf", 3),
]

# (doc, page, value, expected_header_normalized, kind)
# 11.69 corrected: v2 asked for 'fy26'; it sits at c4, which the one-column
# shift pairs with headers[3] = 'Q4 FY26'. The v2 FAIL was a probe defect.
PROBES = [
    ("ER-May26.pdf", 4, "1,756", "q4fy26", "accept"),
    ("ER-May26.pdf", 4, "1,756", "q3fy26", "trap"),
    ("ER-May26.pdf", 4, "1,756", "fy26", "trap"),
    ("ER-May26.pdf", 4, "544", "q4fy26", "accept"),
    ("ER-May26.pdf", 4, "544", "q3fy26", "trap"),
    ("ER-May26.pdf", 4, "544", "fy25", "trap"),
    ("ER-May26.pdf", 4, "462", "fy26", "accept"),
    ("ER-May26.pdf", 4, "462", "q4fy26", "trap"),
    ("ER-May26.pdf", 3, "11.69", "q4fy26", "accept"),
    ("ER-May26.pdf", 3, "11.69", "q3fy26", "trap"),
    ("ER-Aug25.pdf", 3, "8,673", "q1fy26", "accept"),
    ("ER-Aug25.pdf", 3, "8,673", "q1fy25", "trap"),
    ("ER-May26.pdf", 5, "907", "q4fy26", "accept"),
    ("ER-May26.pdf", 5, "907", "q4fy25", "trap"),
]

NARRATIVE_PROBES = [
    ("AR-FY26.pdf", 282, "2.18"),
    ("AR-FY26.pdf", 282, "19.40"),
    ("AR-FY26.pdf", 282, "19.20"),
    ("AR-FY26.pdf", 282, "2.16"),
]

CONFIGS = ("A/coexist", "A/supersede", "B/coexist", "C/vacant")


# ---------------------------------------------------------------------------
def build_db() -> Path:
    from ingest.pipeline import ingest_folder

    if DB_PATH.exists():
        DB_PATH.unlink()
    ingest_folder(str(DOCS_DIR), str(DB_PATH))
    return DB_PATH


def page(con, filename: str, n: int):
    row = con.execute(
        "SELECT id FROM documents WHERE filename = ?", (filename,)
    ).fetchone()
    assert row is not None, f"{filename} not ingested"
    r = con.execute(
        "SELECT text, table_json FROM snippets WHERE doc_id = ? AND page = ?",
        (row[0], n),
    ).fetchone()
    assert r is not None, f"{filename} p{n} missing"
    return r[0], r[1]


def normalize_tables(table_json):
    if not table_json:
        return []
    data = json.loads(table_json) if isinstance(table_json, str) else table_json
    if not isinstance(data, list) or not data:
        return []
    if isinstance(data[0], list) and data[0] and not isinstance(data[0][0], list):
        return [data]
    return [t for t in data if isinstance(t, list)]


def cell(x) -> str:
    return "" if x is None else str(x)


def norm_header(h: str) -> str:
    return re.sub(r"\s+", "", cell(h)).casefold()


# ---------------------------------------------------------------------------
def candidates(headers, row, variant: str, mode: str = "coexist"):
    headers = [cell(h) for h in headers]
    row = [cell(v) for v in row]

    def hdr_at(c):
        return headers[c] if c < len(headers) else ""

    exact = [(c, hdr_at(c), row[c]) for c in range(1, len(row))]

    if variant == "B":
        H = [(j, h) for j, h in enumerate(headers) if j >= 1 and h.strip()]
        R = [(c, v) for c, v in enumerate(row) if c >= 1 and v.strip()]
    else:  # A and C count over the whole row / whole header list
        H = [(j, h) for j, h in enumerate(headers) if h.strip()]
        R = [(c, v) for c, v in enumerate(row) if v.strip()]

    compacted = []
    fired = len(R) == len(H) and len(H) > 1
    if fired:
        for (c, v), (_, h) in zip(R, H):
            if c < 1:
                continue
            if variant == "C" and hdr_at(c).strip():
                continue  # vacant-header rule: exact position already speaks
            compacted.append((c, h, v))

    if variant == "C" or mode == "coexist":
        out, seen = [], set()
        for t in exact + compacted:
            if t not in seen:
                seen.add(t)
                out.append(t)
        return out, fired
    covered = {c for c, _, _ in compacted}
    return [t for t in exact if t[0] not in covered] + compacted, fired


def offered_from_tables(tables, value, variant, mode):
    hits, found = set(), False
    for tbl in tables:
        if len(tbl) < 2:
            continue
        for row in tbl[1:]:
            if not row:
                continue
            cands, _ = candidates(tbl[0], row, variant, mode)
            for _, hdr, txt in cands:
                try:
                    if cell(txt).strip() and values_equivalent(value, txt):
                        found = True
                        hits.add(norm_header(hdr))
                except Exception:
                    pass
    return hits, found


# ---------------------------------------------------------------------------
def stage2(con):
    print("=" * 78)
    print("STAGE 2 — CONFIGURATION COMPARISON (real corpus)")
    print("=" * 78)
    rows, shipped_bad = [], 0
    totals = {c: 0 for c in CONFIGS}

    for doc, pg, value, expect, kind in PROBES:
        _, tj = page(con, doc, pg)
        tables = normalize_tables(tj)
        cells = []
        for cfg in CONFIGS:
            variant, mode = cfg.split("/")
            hits, found = offered_from_tables(tables, value, variant, mode)
            if not found:
                cells.append("INCONCL")
                continue
            matched = expect in hits
            ok = matched if kind == "accept" else not matched
            totals[cfg] += int(ok)
            cells.append(("PASS" if ok else "FAIL") + ("*" if matched else ""))
        if cells[0] != "PASS" and cells[0] != "PASS*":
            shipped_bad += 1
        rows.append((f"{doc.split('-')[0]} p{pg} {value} {kind[:3]}/{expect}", cells))

    print(f"{'probe':<34} " + " ".join(f"{c:<13}" for c in CONFIGS))
    for label, cells in rows:
        print(f"{label:<34} " + " ".join(f"{c:<13}" for c in cells))
    print("\ntotals (must be all-pass to be eligible):")
    for c in CONFIGS:
        print(f"  {c:<13} {totals[c]}/{len(PROBES)}")
    print("\n  * = offered under the expected header (for a trap: trap broke)")

    print("\nHARNESS SELF-CHECK")
    if shipped_bad:
        print(f"  (!) shipped config non-passing on {shipped_bad} probe(s) —")
        print("      probe spec is suspect, not the code. Do NOT issue Part B.")
    else:
        print("  OK — shipped config reproduces shipped behaviour.")
    return shipped_bad


# ---------------------------------------------------------------------------
def stage4():
    """Shapes the real corpus does not contain. Asserted, not measured."""
    print("\n" + "=" * 78)
    print("STAGE 4 — SYNTHETIC SHAPES (D1 harm case + offset regression)")
    print("=" * 78)

    cases = [
        (
            "D1 harm: sparse data row, empty corner, value under a REAL header",
            ["", "Q4 FY26", "Q3 FY26", "FY26"],
            ["Novelis EBITDA/t", "544", "", "462"],
            "544",
            {"must_offer": "q4fy26", "must_not_offer": "q3fy26"},
        ),
        (
            "offset regression: label-inclusive one-column shift (real ER shape)",
            ["", "Particulars", "", "", "UOM", "", "", "Q4 FY25", "", "", "Q4 FY26"],
            ["Shipments", "", "", "KT", "", "", "957", "", "", "844", ""],
            "844",
            {"must_offer": "q4fy26", "must_not_offer": "q4fy25"},
        ),
        (
            "genuinely sparse: guard must fail closed",
            ["", "Q4 FY26", "Q3 FY26", "FY26"],
            ["Label", "544", "", ""],
            "544",
            {"must_offer": "q4fy26", "must_not_offer": "q3fy26"},
        ),
    ]

    ok_all = True
    for title, headers, row, value, want in cases:
        print(f"\n{title}")
        for cfg in CONFIGS:
            variant, mode = cfg.split("/")
            cands, fired = candidates(headers, row, variant, mode)
            hits = {
                norm_header(h)
                for _, h, t in cands
                if cell(t).strip() and values_equivalent(value, t)
            }
            good = want["must_offer"] in hits and want["must_not_offer"] not in hits
            ok_all &= good if cfg == "C/vacant" else True
            print(f"  {cfg:<13} guard_fired={str(fired):<5} "
                  f"offered={sorted(hits) or '[]'}  "
                  f"{'OK' if good else 'VIOLATION'}")
    print("\nC/vacant must be OK on all three. Any VIOLATION kills the rule.")
    return ok_all


# ---------------------------------------------------------------------------
PATTERN = re.compile(
    r"\(?\s*(?:[\$\u20b9]|USD|INR|Rs\.?|RS)?\s*\d+(?:,\d+)*(?:\.\d+)?\s*"
    r"(?:%|\b(?:crore|crores|lakh|lakhs|thousand|thousands|million|millions|"
    r"mn|billion|billions|bn)\b)*\s*\)?",
    re.IGNORECASE,
)
CORE_LOOSE = re.compile(r"(?:[\$\u20b9]|USD|INR|Rs\.?|RS)?\s*\d", re.IGNORECASE)
CORE_ANCHORED = re.compile(r"[\$\u20b9]|\d")


def absorbed(text: str, anchor: str):
    core_re = CORE_LOOSE if anchor == "loose" else CORE_ANCHORED
    for m in PATTERN.finditer(text):
        s, e = m.span()
        ms = m.group(0)
        sign = False
        cm = core_re.search(ms)
        if cm:
            core = s + cm.start()
            if core > 0 and text[core - 1] in ("+", "-") and text[core].isdigit():
                before = text[core - 2] if core > 1 else None
                if before is None or before.isspace() or before in ("(", "\u20b9", "$"):
                    s, ms, sign = core - 1, text[core - 1:e], True
        yield ms, sign


def stage3(con):
    print("\n" + "=" * 78)
    print("STAGE 3 — D3 NARRATIVE SIGN ANCHOR (confirmatory; neutral in v1+v2)")
    print("=" * 78)
    for doc, pg, value in NARRATIVE_PROBES:
        text, _ = page(con, doc, pg)
        line = f"{doc} p{pg} {value:<8}"
        for anchor in ("loose", "anchored"):
            found = sum(1 for ms, _ in absorbed(text, anchor)
                        if values_equivalent(value, ms))
            neg = sum(1 for ms, sg in absorbed(text, anchor) if sg and value in ms)
            line += f" | {anchor}: match={found} signed={neg}"
        print(line)


def main():
    if not (DOCS_DIR / "AR-FY26.pdf").exists():
        sys.exit("docs/ not present — run from repo root")
    print("ingesting corpus (~2 min)…")
    build_db()
    con = sqlite3.connect(str(DB_PATH))
    bad = stage2(con)
    stage3(con)
    ok = stage4()
    con.close()
    DB_PATH.unlink(missing_ok=True)
    print("\n" + "=" * 78)
    print("READY FOR PART B" if (not bad and ok) else "NOT READY — see flags above")
    print("=" * 78)


if __name__ == "__main__":
    main()
