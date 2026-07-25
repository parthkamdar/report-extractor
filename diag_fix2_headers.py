"""diag_fix2_headers.py — pre-flight for PACKET-3C-FIX-2. Read-only; throwaway DB.

For the six corpus-grounded table-mode passes in test_verify_fix1.py, finds every
real (value, row)-matching cell in docs/ and reports the raw header string with a
subset-vs-equality verdict. 'BREAKS' = passes today under token-subset but would
fail under the FIX-2 normalized-equality check.
"""
import sqlite3
import tempfile
from pathlib import Path

from ingest.pipeline import ingest_folder
from extract.verify import (
    tables_from_json,
    find_in_tables,
    labels_match,
    normalize_label,
)

SPECS = [
    ("1,756", ("ebitda tonne",), ("Q4 FY26",)),
    ("544", ("ebitda tonne",), ("Q4 FY26",)),
    ("462", ("ebitda tonne",), ("FY26",)),
    ("11.69", ("eps basic",), ("Q4 FY26",)),
    ("8,673", ("ebitda",), ("Q1 FY26",)),
    ("907", ("segment ebitda",), ("Q4 FY26",)),
]


def headers_match(variant: str, header: str) -> bool:
    v = normalize_label(variant)
    return bool(v) and v == normalize_label(header)


def main() -> None:
    db = Path(tempfile.mkdtemp()) / "diag.db"
    ingest_folder("docs", str(db))
    con = sqlite3.connect(str(db))
    rows = con.execute(
        "SELECT d.filename, s.page, s.table_json FROM snippets s"
        " JOIN documents d ON s.doc_id = d.id"
        " WHERE s.table_json IS NOT NULL AND s.table_json != ''"
    ).fetchall()

    any_breaks = False
    for value, row_vars, col_vars in SPECS:
        print(f"\n=== value={value!r} rows={row_vars} cols={col_vars}")
        seen = False
        for fn, page, tj in rows:
            for m in find_in_tables(value, tables_from_json(tj)):
                if any(labels_match(v, m.row_label) for v in row_vars):
                    seen = True
                    subset = any(labels_match(h, m.col_header) for h in col_vars)
                    equal = any(headers_match(h, m.col_header) for h in col_vars)
                    verdict = "ok" if subset == equal else "BREAKS"
                    if verdict == "BREAKS":
                        any_breaks = True
                    print(
                        f"  {fn} p{page}: header={m.col_header!r}"
                        f" subset={subset} equality={equal}  {verdict}"
                    )
        if not seen:
            print("  (no row-matching cells found in any table)")

    print("\nRESULT:", "BREAKS FOUND — packet needs revision" if any_breaks
          else "clean — equality matches subset on all real headers")


if __name__ == "__main__":
    main()
