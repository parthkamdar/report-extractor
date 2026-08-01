"""diag_ghg_1920_vs_194.py — why does verify approve the table 19.4 for
ghg_intensity_fy26 when ground truth expects the narrative 19.20?

Read-only, NO live models (pure verify + page inspection — runs in seconds).
Reconstructs the EXACT VerifySpec resolve_cell builds for this cell (seed row
variants + period_variants(period) + seed col extras), then for each retrieved
GHG page dumps:
  * every table cell equal to 19.4 / 19.20, with its (row_label, col_header) and
    the FULL header row + matching row of the containing table (so a period
    mis-attribution — 19.4 sitting under an FY25 column matched as FY26 — is
    visible);
  * verify_cell()'s verdict for each value (passed / mode / matched labels /
    fail_reason);
  * narrative occurrences of 19.20 / 19.4 with context.

Temp copy of corpus.db; real corpus untouched. Clean terminal; Ollama not needed.
"""
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path

from extract.acceptance import build_run_plan
from extract.ladder import (
    fallback_variants, load_page, load_seed, lookup_variants, period_variants,
)
from extract.verify import (
    VerifySpec, find_in_tables, tables_from_json, values_equivalent, verify_cell,
)
import retrieval.search

CORPUS_DB = "corpus.db"
SEED_PATH = Path("extract/label_map_seed.json")
GT_PATH = Path("tests/retrieval/ground_truth.json")
QID = "ghg_intensity_fy26"
COMPANY = "Hindalco"
VALUES = ["19.4", "19.20"]


def ctx(text: str, needle: str, pad: int = 90):
    out = []
    for m in re.finditer(re.escape(needle), text):
        s, e = max(0, m.start() - pad), min(len(text), m.end() + pad)
        out.append(text[s:e].replace("\n", " "))
    return out


def main() -> None:
    import json
    gt = json.loads(GT_PATH.read_text(encoding="utf-8"))
    item = {it.question_id: it for it in build_run_plan(gt, company=COMPANY)}[QID]
    req = item.request
    print(f"question={QID}  metric={req.metric!r}  segment={req.segment!r}  period={req.period!r}")
    print(f"query={item.query!r}  document={item.document!r}")
    exp = (gt_by := {q['id']: q for q in gt['questions']})[QID].get("expected")
    print(f"expected (GT) = {exp}")

    tmp = Path(tempfile.mkdtemp()) / "corpus_ghg.db"
    shutil.copy(CORPUS_DB, tmp)
    conn = sqlite3.connect(str(tmp))
    load_seed(conn, str(SEED_PATH))

    variants = lookup_variants(conn, req.company, req.segment, req.metric) \
        or fallback_variants(req.metric, req.period)
    base_cols = period_variants(req.period)
    extra_cols = tuple(c for c in variants.col_header_variants if c not in base_cols)
    col_vars = base_cols + extra_cols
    print(f"\nSPEC row_variants = {variants.row_label_variants}")
    print(f"SPEC col_variants = {col_vars}  (base={base_cols} extras={extra_cols})")

    def spec_for(v): return VerifySpec(v, variants.row_label_variants, col_vars)

    seen = set()
    for k in (3, 5):
        for hit in retrieval.search.search(str(tmp), item.query, k=k, document=item.document):
            if hit.snippet_id in seen:
                continue
            seen.add(hit.snippet_id)
            page = load_page(conn, hit.snippet_id)
            tables = tables_from_json(page.table_json)
            print(f"\n{'='*72}\n{page.filename} p{page.page_number}  (snippet {hit.snippet_id}, {len(tables)} tables)")

            for val in VALUES:
                cells = find_in_tables(val, tables)
                for cm in cells:
                    print(f"  TABLE {val}: row={cm.row_label!r} col={cm.col_header!r} cell={cm.cell_text!r}")
                    t = tables[cm.table_index]
                    print(f"     headers = {t.headers}")
                    print(f"     row     = {t.rows[cm.row_index]}")
                vres = verify_cell(spec_for(val), page.page_text, tables)
                print(f"  VERIFY {val}: passed={vres.passed} mode={vres.mode} "
                      f"row={vres.matched_row_label!r} col={vres.matched_col_header!r} "
                      f"fail={vres.fail_reason!r}")
                for c in ctx(page.page_text, val)[:3]:
                    print(f"     narr {val}: …{c}…")

    conn.close()
    print(f"\n{'='*72}\nRead: if 19.4's col_header is an FY25 (or other) header matched as FY26 "
          "→ period mis-attribution (verify hole). If it's a real FY26 header but a "
          "different row/scope → seed-variant issue. If 19.20 appears only in narrative "
          "→ the right answer is prose-only and 3a correctly must not source the table 19.4.")


if __name__ == "__main__":
    main()
