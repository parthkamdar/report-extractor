"""proto_narrative_ruleF.py — Rule-F narrative tightening + watch-item root-cause.
Supersedes the strict-rule prototype (which over-refused downstream_q1 229 and
made the gate unreachable). Read-only; NO models.

RULE F (destined for verify.py narrative branch): confirm a period only if the
window holds <= 1 period token BEYOND the requested period. i.e. one comparison
period is fine (normal YoY/QoQ prose); two-plus extra = flattened multi-year
table -> period_ambiguous -> fail. Strictly safer than shipped subset (unlimited
extras), still kills GHG.

Sections:
  1. GHG p123 — 19.4 AND 19.20 must flag (>=3 extra periods).
  2. Regression scan over live results DBs — under Rule F, downstream_q1 229 must
     STOP flipping (its window adds only FY25); nothing else should flip.
  3. Watch-item root-cause (from report.json, no models): flag_reason + whether the
     expected page was even retrieved (hits) + Rule-F verify verdict at that page.
     Distinguishes 'not_found/retrieval' (fixable) from 'ambiguous conflicting
     values' (= segment problem, Phase 4, NOT fixable in 3D-fix).

Temp copy of corpus.db; results DBs + report read-only.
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
REPORT_PATH = RESULTS_DIR / "report.json"
COMPANY = "Hindalco"
WATCH_ITEMS = ["downstream_ebitda_per_tonne_q4fy26", "novelis_ebitda_per_tonne_fy26_ar"]

_PERIOD_TOKEN = re.compile(r'\bQ[1-4]\b|\bFY\d{2}\b', re.I)


def periods(text) -> set:
    return {m.group(0).upper() for m in _PERIOD_TOKEN.finditer(text or "")}


def ruleF_flips(vres) -> bool:
    """Narrative pass flips to FLAG iff >1 period token beyond the matched col."""
    if not (vres.passed and vres.mode == "narrative"):
        return False
    extra = periods(vres.source_string) - periods(vres.matched_col_header or "")
    return len(extra) > 1


def main() -> None:
    gt = json.loads(GT_PATH.read_text(encoding="utf-8"))
    gt_by_id = {q["id"]: q for q in gt["questions"]}
    item_by_id = {it.question_id: it for it in build_run_plan(gt, company=COMPANY)}
    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    rep_entries = report["questions"]

    tmp = Path(tempfile.mkdtemp()) / "corpus_ruleF.db"
    shutil.copy(CORPUS_DB, tmp)
    conn = sqlite3.connect(str(tmp))
    load_seed(conn, str(SEED_PATH))

    def spec_from(co, seg, met, per, val):
        v = lookup_variants(conn, co, seg, met) or fallback_variants(met, per)
        base = period_variants(per)
        extras = tuple(c for c in v.col_header_variants if c not in base)
        return VerifySpec(val, v.row_label_variants, base + extras)

    def snippet_for(fn, pg):
        r = conn.execute("SELECT s.id FROM snippets s JOIN documents d ON s.doc_id=d.id "
                         "WHERE d.filename=? AND s.page=?", (fn, pg)).fetchone()
        return r[0] if r else None

    def verify_at(co, seg, met, per, val, fn, pg):
        sid = snippet_for(fn, pg)
        if sid is None:
            return None
        p = load_page(conn, sid)
        return verify_cell(spec_from(co, seg, met, per, val), p.page_text,
                           tables_from_json(p.table_json))

    # 1 — GHG
    print("=" * 74 + "\nGHG p123 under Rule F")
    g = item_by_id["ghg_intensity_fy26"].request
    for val in ("19.4", "19.20"):
        v = verify_at(g.company, g.segment, g.metric, g.period, val, "AR-FY26.pdf", 123)
        final = "FLAG" if (not v.passed or ruleF_flips(v)) else "PASS"
        print(f"  {val}: shipped={v.passed}/{v.mode} extra={sorted(periods(v.source_string)-periods(v.matched_col_header or ''))} -> {final}")

    # 2 — regression scan under Rule F
    print("\n" + "=" * 74 + "\nREGRESSION SCAN under Rule F (downstream_q1 must NOT flip now)")
    for k in (3, 5):
        rp = RESULTS_DIR / f"results_k{k}.db"
        if not rp.exists():
            print(f"  [k={k}] missing"); continue
        rc = sqlite3.connect(f"file:{rp}?mode=ro", uri=True)
        rows = rc.execute("SELECT company,segment,metric,period,value,filename,page_number "
                          "FROM results WHERE state='sourced'").fetchall()
        rc.close()
        flipped = 0
        for (co, seg, met, per, val, fn, pg) in rows:
            v = verify_at(co, seg, met, per, val, fn, pg)
            if v is None:
                print(f"  [k={k}] {met} {per}: page not found — CHECK"); continue
            if ruleF_flips(v):
                flipped += 1
                print(f"  [k={k}] *** FLIP: {met} {per} val={val!r} "
                      f"extra={sorted(periods(v.source_string)-periods(v.matched_col_header or ''))}")
            elif v.mode == "narrative":
                print(f"  [k={k}] ok narrative single-comparison: {met} {per} val={val!r}")
        print(f"  [k={k}] scanned {len(rows)} sourced; flips={flipped}")

    # 3 — watch-item root-cause (no models)
    print("\n" + "=" * 74 + "\nWATCH-ITEMS — why did they flag live, and is the pass reachable?")
    for qid in WATCH_ITEMS:
        item = item_by_id[qid]
        req = item.request
        exp = gt_by_id[qid].get("expected") or {}
        val, pages = exp.get("value"), exp.get("pages", [])
        print(f"\n  {qid}  expected={val!r} pages={pages} document={item.document!r}")
        for e in [x for x in rep_entries if x["question_id"] == qid]:
            hits = e.get("hits", [])
            exp_sids = {snippet_for(item.document, p) for p in pages}
            in_hits = sorted(s for s in exp_sids if s in set(hits))
            print(f"    k={e['k']}: state={e['state']} flag_reason={e.get('flag_reason')!r} "
                  f"hits={hits}")
            print(f"          expected-page snippet(s)={sorted(s for s in exp_sids if s)} "
                  f"in_hits={in_hits or 'NONE (retrieval gap)'}")
        for pg in pages:
            v = verify_at(req.company, req.segment, req.metric, req.period, val, item.document, pg)
            if v is None:
                print(f"    verify {val}@p{pg}: page not found"); continue
            verdict = ("PASS" if v.passed and not ruleF_flips(v)
                       else "FLAG(ruleF multi-period)" if v.passed else f"FLAG({v.fail_reason})")
            print(f"    verify {val}@p{pg}: shipped={v.passed}/{v.mode} -> Rule F: {verdict}")

    conn.close()
    print("\n" + "=" * 74)
    print("READ: if a watch-item's flag_reason is 'ambiguous: conflicting verified values' "
          "-> segment problem (Phase 4), NOT reachable in 3D-fix. If 'not_found' AND expected "
          "page is in_hits AND Rule F verdict is PASS -> reachable, pass depends only on the "
          "model returning the value there (small live check). If expected page NOT in_hits "
          "-> retrieval gap.")


if __name__ == "__main__":
    main()
