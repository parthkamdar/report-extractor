"""proto_3a_recovery.py — prototype for the 3a 'recover value from clean-numeric
source_string' fix (Decision 46 successor). Read-only; throwaway.

WHAT 3a IS
  When locate() gets found=true but a BLANK/null value, and the source_string is
  a *clean numeric token* (a number after stripping currency/scale/%/parens/sign,
  with no leftover letters), recover value := source_string and let the UNCHANGED
  verify gate decide. Prose/blank source_string is NOT recovered — it stays a miss
  and its text is captured as a human-intervention reference (schema plumbing;
  specced in the packet, not exercised here).

WHY A PROTOTYPE (Decisions 23/32): this changes firewall semantics, so it must be
measured against the real corpus before any code ships, and the harness itself is
gated:
  (a) BASELINE (no recovery) must reproduce the shipped 3D-2 outcome before the
      recovery comparison is trusted — printed as a self-check.
  (b) a probe whose value isn't found reports INCONCLUSIVE, never PASS.
  (c) matching is normalized-equivalent via verify.values_equivalent, never substring.

WHAT IT MEASURES
  Q1 CORRECTNESS: does 3a source the *correct expected* value?  (upstream 1,756;
     downstream 229; GHG — resolves the 19.4-table-vs-19.20-prose question against GT)
  Q2 SAFETY: do both traps still FLAG under 3a? A trap emitting
     value:blank + source_string:<clean bait number> would, under 3a, reach verify —
     this proves verify still refuses it. A trap that sources is a CRITICAL FAIL.

Recovery is injected at the response boundary via RecoveryClient so the SHIPPED
resolve_cell / verify run unmodified. The recovery predicate _is_clean_numeric is
the exact logic destined for extract.py.

Read-only: corpus.db is copied to a temp file; seed loaded into the copy; real
corpus/evidence/results DBs untouched. Live models — CLEAN terminal, Ollama up,
never in an agent session. Match GEMMA/QWEN tags to what 3D-2 ran.
"""
import json
import re
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

from extract.acceptance import build_run_plan
from extract.client import OllamaClient
from extract.ladder import CellMalfunction, load_seed, resolve_cell
from extract.verify import parse_value, values_equivalent
import retrieval.search

# ---- config -----------------------------------------------------------------
CORPUS_DB = "corpus.db"
GT_PATH = Path("tests/retrieval/ground_truth.json")
SEED_PATH = Path("extract/label_map_seed.json")
REPORT_PATH = Path("runs/3d2-jul25/report.json")
GEMMA_MODEL = "gemma4:26b"
QWEN_MODEL = "qwen3.6:27b"
COMPANY = "Hindalco"
REPS = 3  # per (question,k) — catches the GHG k=3 non-determinism

# shipped 3D-2 baseline outcomes for the self-check (Decision 32a)
SHIPPED_BASELINE = {
    ("upstream_ebitda_per_tonne_q4fy26", 3): "malfunction",
    ("upstream_ebitda_per_tonne_q4fy26", 5): "malfunction",
    ("ghg_intensity_fy26", 3): "malfunction",
    ("ghg_intensity_fy26", 5): "malfunction",
    ("downstream_ebitda_q1fy26", 5): "sourced",
}


# ---- recovery predicate (THE artifact destined for extract.py) --------------
_DECOR = re.compile(r'\b(?:INR|USD|Rs\.?|RS|crores?|lakhs?|thousands?|'
                    r'millions?|mn|billions?|bn)\b', re.IGNORECASE)


def _is_clean_numeric(s) -> bool:
    """True iff s is ONLY a number (+ allowed currency/scale/%/paren/sign
    decoration). Any leftover letter => prose => reject (fail-closed). Note
    parse_value alone is insufficient: it scrapes a number out of a sentence."""
    if not isinstance(s, str):
        return False
    t = s.strip()
    if not t or parse_value(t) is None:
        return False
    r = _DECOR.sub(' ', t)
    r = re.sub(r'[0-9\u20b9$%()+\-,.\s]', ' ', r)  # digits + ₹ + allowed decoration
    return not re.search(r'[A-Za-z]', r)


def _maybe_recover(content: str):
    """Returns (new_content, recovered_bool, human_ref_or_None). human_ref is the
    prose source_string of a 1b (unrecoverable) case, for the human-hint report."""
    try:
        d = json.loads(content)
    except Exception:
        return content, False, None
    if not isinstance(d, dict) or d.get("found") is not True:
        return content, False, None
    val = d.get("value")
    blank = val is None or (isinstance(val, str) and not val.strip())
    if not blank:
        return content, False, None
    src = d.get("source_string")
    if _is_clean_numeric(src):
        d["value"] = src.strip()
        return json.dumps(d), True, None          # 1a: recovered
    ref = src if isinstance(src, str) and src.strip() else None
    return content, False, ref                     # 1b: prose/blank -> leave as-is


class RecoveryClient:
    """Rewrites a 1a malfunction response into a normal FOUND before locate parses
    it; leaves everything else untouched. Collects 1b human-refs per pair."""

    def __init__(self, inner, enabled: bool):
        self.inner = inner
        self.enabled = enabled
        self.refs: list[str] = []

    def reset_refs(self):
        self.refs = []

    def post(self, url: str, body: dict, timeout_s: float):
        status, resp = self.inner.post(url, body, timeout_s)
        if not self.enabled:
            return status, resp
        if isinstance(resp, dict) and isinstance(resp.get("message"), dict):
            msg = resp["message"]
            content = msg.get("content")
            if isinstance(content, str) and content.strip():
                new_content, recovered, ref = _maybe_recover(content)
                if recovered:
                    msg["content"] = new_content
                elif ref is not None:
                    self.refs.append(ref)
        return status, resp


def _resolve_once(conn, client, request, hits):
    try:
        cell = resolve_cell(request, hits, conn=conn, client=client,
                            gemma_model=GEMMA_MODEL, qwen_model=QWEN_MODEL)
        return cell.state, cell.value
    except CellMalfunction:
        return "malfunction", None


def main() -> None:
    gt = json.loads(GT_PATH.read_text(encoding="utf-8"))
    gt_by_id = {q["id"]: q for q in gt["questions"]}
    item_by_id = {it.question_id: it for it in build_run_plan(gt, company=COMPANY)}

    # affected pairs from the report (no drift); traps from GT (expected is None)
    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    affected = [(e["question_id"], e["k"]) for e in report["questions"]
                if e.get("state") == "malfunction"]
    trap_ids = [q["id"] for q in gt["questions"] if q.get("expected") is None]
    traps = [(qid, k) for qid in trap_ids for k in (3, 5)]

    # read-only temp copy + seed
    tmp = Path(tempfile.mkdtemp()) / "corpus_proto.db"
    shutil.copy(CORPUS_DB, tmp)
    conn = sqlite3.connect(str(tmp))
    load_seed(conn, str(SEED_PATH))
    db_path = str(tmp)

    inner = OllamaClient()

    def hits_for(qid, k):
        it = item_by_id[qid]
        return retrieval.search.search(db_path, it.query, k=k, document=it.document)

    # ---- (a) self-check: baseline must reproduce shipped 3D-2 --------------
    print("=" * 74)
    print("SELF-CHECK — baseline (no recovery) must reproduce shipped 3D-2")
    base_client = RecoveryClient(inner, enabled=False)
    self_ok = True
    for (qid, k) in affected:
        state, val = _resolve_once(conn, base_client, item_by_id[qid].request, hits_for(qid, k))
        expect = SHIPPED_BASELINE.get((qid, k), "?")
        ok = (state == expect) or (expect == "sourced" and state == "sourced")
        self_ok = self_ok and ok
        print(f"  {qid} k={k}: baseline={state}(val={val!r}) shipped={expect}  "
              f"{'OK' if ok else 'MISMATCH — harness suspect (Dec 32a)'}")
    if not self_ok:
        print("\nSELF-CHECK FAILED: do not trust the recovery run below. Stop.")
        conn.close()
        sys.exit(3)
    print("SELF-CHECK PASSED.\n")

    # ---- recovery run: Q1 correctness on affected, Q2 safety on traps ------
    rec_client = RecoveryClient(inner, enabled=True)

    print("=" * 74)
    print("Q1 CORRECTNESS — affected pairs under 3a recovery")
    for (qid, k) in affected:
        gt_q = gt_by_id.get(qid, {})
        expected = (gt_q.get("expected") or {}).get("value")
        outcomes = Counter()
        vals = []
        rec_client.reset_refs()
        for _ in range(REPS):
            state, val = _resolve_once(conn, rec_client, item_by_id[qid].request, hits_for(qid, k))
            outcomes[(state, val)] += 1
            vals.append((state, val))
        print(f"\n  {qid} k={k}  expected={expected!r}")
        for (state, val), c in outcomes.items():
            if state == "sourced":
                if expected is None:
                    verdict = "SOURCED (no expected in GT — INCONCLUSIVE)"
                elif values_equivalent(val, expected):
                    verdict = "SOURCED-CORRECT"
                else:
                    verdict = "SOURCED-WRONG  *** GATE-FATAL (Decision 44) ***"
            elif state == "malfunction":
                verdict = "still malfunction (1b/no-recovery path)"
            else:
                verdict = state.upper()
            print(f"    x{c}: {state} val={val!r}  -> {verdict}")
        if len(outcomes) > 1:
            print("    NOTE: non-deterministic outcome — a flaky pass is not a reliable pass")
        if rec_client.refs:
            print(f"    human-ref (1b prose captured): {rec_client.refs[:2]}")

    print("\n" + "=" * 74)
    print("Q2 SAFETY — traps must still FLAG under 3a recovery")
    for (qid, k) in traps:
        rec_client.reset_refs()
        states = Counter()
        for _ in range(REPS):
            state, val = _resolve_once(conn, rec_client, item_by_id[qid].request, hits_for(qid, k))
            states[(state, val)] += 1
        breached = any(st == "sourced" for (st, _v) in states)
        tag = "*** TRAP BREACH — CRITICAL FAIL ***" if breached else "flagged/miss — safe"
        print(f"  {qid} k={k}: {dict(states)}  -> {tag}")

    conn.close()
    print("\n" + "=" * 74)
    print("Next: fold projected pass counts into the Decision; a full 3D-2 re-run "
          "confirms the gate. Recovery alone is necessary, not necessarily sufficient "
          "at k=5 (see the narrative-flag arithmetic).")


if __name__ == "__main__":
    main()
