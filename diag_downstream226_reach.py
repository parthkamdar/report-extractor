"""diag_downstream226_reach.py — is downstream_ebitda_per_tonne_q4fy26 (=226)
reachable? It flagged live as 'not_found' though p5 is retrieved and verify passes
226@p5. So the blocker is the LOCATE step. This asks what the model actually emits
on p5, and whether 3a would rescue it.

Part A: locate() directly on snippet 470 (p5), N reps, Gemma then Qwen. Classifies
each response:
   FOUND-226            model returns 226 cleanly -> would source (live miss = non-determinism)
   1A-RECOVERABLE-226   found=true, value blank, source_string ~226 -> 3a RECOVERS -> reachable
   NOT_FOUND            model declines -> 3a can't help (locate/vocabulary miss)
   OTHER                anything else (dumped)
Part B: full resolve_cell with 3a recovery ON, N reps at k=3 and k=5 — the end-to-
end source-226 rate (Rule F leaves 226@p5 passing, so this reflects future behaviour).

Read-only temp copy; live models; clean terminal, not in an agent session.
"""
import json
import shutil
import sqlite3
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from extract.acceptance import build_run_plan
from extract.client import OllamaClient
from extract.extract import LocateRequest, locate
from extract.ladder import CellMalfunction, load_page, load_seed, resolve_cell
from extract.verify import parse_value, values_equivalent

import re
CORPUS_DB = "corpus.db"
SEED_PATH = Path("extract/label_map_seed.json")
GT_PATH = Path("tests/retrieval/ground_truth.json")
COMPANY = "Hindalco"
QID = "downstream_ebitda_per_tonne_q4fy26"
SNIPPET_P5 = 470
GEMMA_MODEL = "gemma4:26b"
QWEN_MODEL = "qwen3.6:27b"
LOCATE_REPS = 8
RESOLVE_REPS = 5

_DECOR = re.compile(r'\b(?:INR|USD|Rs\.?|RS|crores?|lakhs?|thousands?|millions?|mn|billions?|bn)\b', re.I)


def _is_clean_numeric(s) -> bool:
    if not isinstance(s, str):
        return False
    t = s.strip()
    if not t or parse_value(t) is None:
        return False
    r = re.sub(r'[0-9\u20b9$%()+\-,.\s]', ' ', _DECOR.sub(' ', t))
    return not re.search(r'[A-Za-z]', r)


@dataclass
class _Hit:
    snippet_id: int


class RecoveryClient:
    def __init__(self, inner, enabled):
        self.inner, self.enabled = inner, enabled

    def post(self, url, body, timeout_s):
        status, resp = self.inner.post(url, body, timeout_s)
        if self.enabled and isinstance(resp, dict) and isinstance(resp.get("message"), dict):
            msg = resp["message"]
            c = msg.get("content")
            if isinstance(c, str) and c.strip():
                try:
                    d = json.loads(c)
                except Exception:
                    d = None
                if isinstance(d, dict) and d.get("found") is True:
                    v = d.get("value")
                    blank = v is None or (isinstance(v, str) and not v.strip())
                    if blank and _is_clean_numeric(d.get("source_string")):
                        d["value"] = d["source_string"].strip()
                        msg["content"] = json.dumps(d)
        return status, resp


def classify(res) -> str:
    if res.outcome == "FOUND" and values_equivalent(res.value or "", "226"):
        return "FOUND-226"
    if res.outcome == "FOUND":
        return f"FOUND-OTHER({res.value!r})"
    if res.outcome == "ERROR" and res.error and res.error.startswith("inconsistent:"):
        # 1a shape?
        try:
            d = json.loads(res.raw_response)
            if _is_clean_numeric(d.get("source_string")) and values_equivalent(d.get("source_string"), "226"):
                return "1A-RECOVERABLE-226"
        except Exception:
            pass
        return f"INCONSISTENT({res.raw_response[:60]!r})"
    if res.outcome == "NOT_FOUND":
        return "NOT_FOUND"
    return f"{res.outcome}:{res.error}"


def main() -> None:
    gt = json.loads(GT_PATH.read_text(encoding="utf-8"))
    item = {it.question_id: it for it in build_run_plan(gt, company=COMPANY)}[QID]
    req = item.request

    tmp = Path(tempfile.mkdtemp()) / "corpus_226.db"
    shutil.copy(CORPUS_DB, tmp)
    conn = sqlite3.connect(str(tmp))
    load_seed(conn, str(SEED_PATH))
    inner = OllamaClient()
    plain = RecoveryClient(inner, enabled=False)

    page = load_page(conn, SNIPPET_P5)
    print(f"{QID}  metric={req.metric!r} segment={req.segment!r} period={req.period!r}")
    print(f"p5 = {page.filename} p{page.page_number} (snippet {SNIPPET_P5})")
    # show where 226 sits in the page text
    idx = page.page_text.find("226")
    if idx >= 0:
        print(f"  ...226 context: …{page.page_text[max(0,idx-90):idx+90].strip()}…")

    print("\n" + "=" * 70 + "\nPART A — locate() on p5, per model")
    for model in (GEMMA_MODEL, QWEN_MODEL):
        cnt = Counter()
        for _ in range(LOCATE_REPS):
            lr = LocateRequest(metric=req.metric, segment=req.segment, period=req.period,
                               page_text=page.page_text, snippet_id=SNIPPET_P5,
                               filename=page.filename, page_number=page.page_number)
            res = locate(lr, client=plain, model=model)
            cnt[classify(res)] += 1
        print(f"  {model}: {dict(cnt)}")

    print("\n" + "=" * 70 + "\nPART B — resolve_cell with 3a recovery ON")
    rec = RecoveryClient(inner, enabled=True)
    for k in (3, 5):
        hits = [_Hit(h.snippet_id) for h in __import__("retrieval.search", fromlist=["search"]).search(str(tmp), item.query, k=k, document=item.document)]
        src = Counter()
        for _ in range(RESOLVE_REPS):
            try:
                cell = resolve_cell(req, hits, conn=conn, client=rec,
                                    gemma_model=GEMMA_MODEL, qwen_model=QWEN_MODEL)
                key = f"{cell.state}:{cell.value!r}" if cell.state == "sourced" else f"{cell.state}:{cell.flag_reason}"
            except CellMalfunction as cm:
                key = f"malfunction:{cm.error[:40]}"
            src[key] += 1
        print(f"  k={k}: {dict(src)}")

    conn.close()
    print("\n" + "=" * 70)
    print("READ: any 1A-RECOVERABLE-226 in Part A, or sourced:'226' in Part B -> reachable "
          "(3a and/or non-determinism gets it). All NOT_FOUND -> honest locate miss, 14/17 "
          "is the ceiling and the gate stays red pending a locate-vocabulary fix (out of 3D-fix).")


if __name__ == "__main__":
    main()
