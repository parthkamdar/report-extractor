"""proto_narrative_period_tighten.py — no-model prototype for the narrative
period-tightening (part 2 of the 3D-fix). Read-only; throwaway.

RULE (destined for verify.py narrative branch): a value is only period-confirmed
in narrative mode if its ±NARRATIVE_CONTEXT_CHARS window contains <= 1 DISTINCT
period-shaped token (Q[1-4] | FY\\d{2}). More than one -> period_ambiguous -> fail.

This models the change CONSERVATIVELY without reimplementing verify_cell: it runs
the real shipped gate, then treats any narrative PASS whose window holds >1 distinct
period token as a flag. Conservative = it can only over-predict regressions, never
hide one, so a clean report is trustworthy and any flip on a needed value gets a
hand check (the real re-search may find a cleaner window this model doesn't credit).

Checks: (1) GHG p123 stops confirming 19.4 AND 19.20; (2) no currently-SOURCED
narrative row in the 3D-2 results DBs regresses; (3) traps stay flagged (monotone —
tightening only turns PASS->FLAG); (4) whether the two watch-items are narrative-
confirmable at all under the rule (thread-3 feasibility).

Temp copy of corpus.db; results DBs opened read-only. No models; clean terminal.
"""
import json
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path

from extract.ladder import (
    fallback_variants, load_page, load_seed, lookup_variants, period_variants,
)
from extract.acceptance import build_run_plan
from extract.verify import VerifySpec, tables_from_json, verify_cell

CORPUS_DB = "corpus.db"
SEED_PATH = Path("extract/label_map_seed.json")
GT_PATH = Path("tests/retrieval/ground_truth.json")
RESULTS_DIR = Path("runs/3d2-jul25")
COMPANY = "Hindalco"
WATCH_ITEMS = ["downstream_ebitda_per_tonne_q4fy26", "novelis_ebitda_per_tonne_fy26_ar"]

_PERIOD_TOKEN = re.compile(r'\bQ[1-4]\b|\bFY\d{2}\b', re.I)


def distinct_periods(window) -> set:
    return {m.group(0).upper() for m in _PERIOD_TOKEN.finditer(window or "")}


def tightened_flips(vres) -> bool:
    """A narrative pass whose window holds >1 distinct period token -> flag."""
    return (vres.passed and vres.mode == "narrative"
            and len(distinct_periods(vres.source_string)) > 1)


def main() -> None:
    gt = json.loads(GT_PATH.read_text(encoding="utf-8"))
    gt_by_id = {q["id"]: q for q in gt["questions"]}
    item_by_id = {it.question_id: it for it in build_run_plan(gt, company=COMPANY)}

    tmp = Path(tempfile.mkdtemp()) / "corpus_tighten.db"
    shutil.copy(CORPUS_DB, tmp)
    conn = sqlite3.connect(str(tmp))
    load_seed(conn, str(SEED_PATH))

    def spec_from(company, segment, metric, period, value):
        v = lookup_variants(conn, company, segment, metric) or fallback_variants(metric, period)
        base = period_variants(period)
        extras = tuple(c for c in v.col_header_variants if c not in base)
        return VerifySpec(value, v.row_label_variants, base + extras)

    def snippet_for(filename, page):
        r = conn.execute(
            "SELECT s.id FROM snippets s JOIN documents d ON s.doc_id=d.id "
            "WHERE d.filename=? AND s.page=?", (filename, page)).fetchone()
        return r[0] if r else None

    def verify_at(company, segment, metric, period, value, filename, page):
        sid = snippet_for(filename, page)
        if sid is None:
            return None, None
        pg = load_page(conn, sid)
        spec = spec_from(company, segment, metric, period, value)
        return verify_cell(spec, pg.page_text, tables_from_json(pg.table_json)), pg

    # ── (1) GHG p123: both candidate numbers must stop confirming ──
    print("=" * 74)
    print("GHG p123 — 19.4 (wrong table val) and 19.20 (expected narrative val)")
    g = item_by_id["ghg_intensity_fy26"].request
    for val in ("19.4", "19.20"):
        vres, _ = verify_at(g.company, g.segment, g.metric, g.period, val, "AR-FY26.pdf", 123)
        if vres is None:
            print(f"  {val}: page not found"); continue
        periods = distinct_periods(vres.source_string) if vres.mode == "narrative" else set()
        flips = tightened_flips(vres)
        print(f"  {val}: shipped passed={vres.passed} mode={vres.mode} "
              f"window_periods={sorted(periods)} -> tightened={'FLAG' if (flips or not vres.passed) else 'PASS'}")

    # ── (2) regression scan: every SOURCED row in the live results DBs ──
    print("\n" + "=" * 74)
    print("REGRESSION SCAN — currently-sourced rows (must not flip unless narrative+multi-period)")
    any_narr = False
    for k in (3, 5):
        rp = RESULTS_DIR / f"results_k{k}.db"
        if not rp.exists():
            print(f"  [k={k}] {rp} missing"); continue
        rc = sqlite3.connect(f"file:{rp}?mode=ro", uri=True)
        rows = rc.execute(
            "SELECT company,segment,metric,period,value,filename,page_number,verify_mode "
            "FROM results WHERE state='sourced'").fetchall()
        rc.close()
        for (co, seg, met, per, val, fn, pg, vmode) in rows:
            vres, _ = verify_at(co, seg, met, per, val, fn, pg)
            if vres is None:
                print(f"  [k={k}] {met} {per}: page {fn} p{pg} not found — CHECK")
                continue
            flip = tightened_flips(vres)
            if vres.mode == "narrative":
                any_narr = True
            if flip:
                print(f"  [k={k}] *** REGRESSION CANDIDATE: {met} {per} val={val!r} "
                      f"narrative window periods={sorted(distinct_periods(vres.source_string))}")
            elif vres.mode == "narrative":
                print(f"  [k={k}] ok(narrative, single-period): {met} {per} val={val!r}")
        print(f"  [k={k}] scanned {len(rows)} sourced rows")
    if not any_narr:
        print("  (no narrative-mode sourced rows in either results DB — table sources are unaffected)")

    # ── (3) traps: monotonicity ──
    print("\n" + "=" * 74)
    print("TRAPS: tightening only turns narrative PASS->FLAG, never FLAG->PASS, so no "
          "trap that flags today can newly source. (Monotone; end-to-end trap flagging "
          "already shown in proto_3a_recovery.)")

    # ── (4) watch-items: thread-3 feasibility under the rule ──
    print("\n" + "=" * 74)
    print("WATCH-ITEMS — is the expected value narrative-confirmable under the tightening?")
    for qid in WATCH_ITEMS:
        q = gt_by_id.get(qid)
        req = item_by_id[qid].request
        exp = (q or {}).get("expected") or {}
        val = exp.get("value")
        pages = exp.get("pages", [])
        print(f"\n  {qid}  expected={val!r} pages={pages}")
        for pg in pages:
            vres, _ = verify_at(req.company, req.segment, req.metric, req.period, val,
                                item_by_id[qid].document, pg)
            if vres is None:
                print(f"    p{pg}: page not found for {item_by_id[qid].document}"); continue
            periods = distinct_periods(vres.source_string) if vres.mode == "narrative" else set()
            note = ("table (unaffected)" if vres.mode == "table"
                    else f"narrative single-period -> CONFIRMABLE" if vres.passed and len(periods) <= 1
                    else f"narrative multi-period {sorted(periods)} -> stays FLAG under rule"
                    if vres.mode == "narrative" else vres.fail_reason)
            print(f"    p{pg}: shipped passed={vres.passed} mode={vres.mode} -> {note}")

    conn.close()
    print("\n" + "=" * 74)
    print("If regression scan is clean and GHG both-flag: rule is safe for 3D. Watch-item "
          "section says whether thread-3 (source one) is feasible via narrative or needs a table.")


if __name__ == "__main__":
    main()
