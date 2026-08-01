"""diag_inconsistent_capture.py — read-only instrument for Decision 46 (3D-fix).

Re-runs ONLY the (question, k) pairs that malfunctioned in the 3D-2 live run and
captures the raw model bytes + engine + timing on the malfunctioning call,
WITHOUT halting the whole run and WITHOUT touching any evidence or results DB.
Throwaway diagnostic.

Design (revised after reading acceptance.py + ladder.py):
  * It DRIVES the shipped extract.ladder.resolve_cell rather than re-implementing
    the sweep — so both Qwen escalation paths (per-page verify-fail retry AND
    clean-miss null escalation) are reproduced exactly, with zero divergence.
    (A hand-rolled sweep had already missed the Pass-1 per-page Qwen retry.)
  * The malfunctioning (question, k) pairs, and the exact ranked hit snippet_ids
    they swept, are read straight out of the 3D-2 report.json — orientation the
    live run already recorded — so this can't drift from what actually ran.
  * metric/segment/period come from acceptance.build_run_plan(gt), which is
    answer-key-isolated by construction (Decision 36).
  * A LoggingClient wraps the real OllamaClient and records every (model,
    response) call. When resolve_cell raises CellMalfunction, the last logged
    response holds the raw bytes; the exception holds page + engine.

Per (question, k) pair it repeats resolve_cell up to CAP times and reports a
label:
    CAPTURED (consistent)  — malfunctioned every sweep, no clean completion
    MIXED (intermittent)   — both a malfunction and a clean completion observed
    TRANSIENT              — CAP sweeps, zero malfunctions (a FINDING; Dec 32b —
                             never collapsed into "fine")
Every captured malfunction has its raw bytes dumped and its JSON shape classified
so we can confirm whether {found:true, value:null} is the only shape that occurs.

COST NOTE: a non-malfunction sweep runs resolve_cell's full Qwen escalation over
the clean-miss pages (~60-290s per Qwen call). The loop early-exits once it has
captured >=1 malfunction AND seen >=1 clean completion. A genuinely transient
pair runs the full CAP of (slow) clean sweeps — lower CAP if that's too long;
a partial run (e.g. 4 clean / 0 malfunction) is still a valid transient-leaning
finding.

Read-only: corpus.db is COPIED to a temp file; the seed is loaded into the copy;
the real corpus, evidence, and all results DBs are never written.

Run from a CLEAN terminal, Ollama up, models pulled — live models, never inside
an agent session (Decision 35). Match GEMMA_MODEL/QWEN_MODEL to whatever 3D-2 ran.
"""
import json
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from extract.acceptance import build_run_plan
from extract.client import OllamaClient
from extract.ladder import CellMalfunction, load_seed, resolve_cell

# ---- config -----------------------------------------------------------------
CORPUS_DB = "corpus.db"
GT_PATH = Path("tests/retrieval/ground_truth.json")
SEED_PATH = Path("extract/label_map_seed.json")
REPORT_PATH = Path("runs/3d2-jul25/report.json")
GEMMA_MODEL = "gemma4:26b"
QWEN_MODEL = "qwen3.6:27b"
COMPANY = "Hindalco"
CAP = 8
INCONSISTENT_PREFIX = "inconsistent:"


@dataclass(frozen=True)
class _Hit:
    """Minimal Hit for resolve_cell: it needs only .snippet_id, list = rank."""
    snippet_id: int


@dataclass
class Malf:
    question_id: str
    k: int
    hits: list          # ranked snippet_ids recorded by the live run
    orient_page: tuple  # (filename, page_number) the live run halted on, or None
    orient_engine: str  # engine the live run halted on, or None
    orient_error: str   # the live error string, or None


def read_malfunctions(report_path: Path) -> list[Malf]:
    """Read malfunctioning (question, k) pairs from the 3D-2 report.json.

    Schema is acceptance.run_acceptance's writer: report['questions'] is a flat
    list of per-(question,k) entries; a malfunction entry has state=='malfunction',
    a 'hits' list of ranked snippet_ids, and a 'malfunction' dict carrying
    error/snippet_id/filename/page_number/engine.
    """
    report = json.loads(report_path.read_text(encoding="utf-8"))
    out: list[Malf] = []
    for e in report.get("questions", []):
        if e.get("state") != "malfunction":
            continue
        m = e.get("malfunction") or {}
        fn = m.get("filename")
        out.append(Malf(
            question_id=e["question_id"],
            k=e["k"],
            hits=list(e.get("hits", [])),
            orient_page=(fn, m.get("page_number")) if fn else None,
            orient_engine=m.get("engine"),
            orient_error=m.get("error"),
        ))
    return out


class LoggingClient:
    """Wraps a real ModelClient; records (model, response_dict) per call so the
    raw bytes of a malfunctioning call can be recovered after resolve_cell raises."""

    def __init__(self, inner):
        self.inner = inner
        self.log: list[tuple] = []

    def reset(self) -> None:
        self.log = []

    def post(self, url: str, body: dict, timeout_s: float):
        status, resp = self.inner.post(url, body, timeout_s)
        self.log.append((body.get("model"), resp))
        return status, resp


def _extract_raw(resp_dict) -> str:
    """Mirror locate()'s raw_response extraction: content, else thinking."""
    if isinstance(resp_dict, dict) and isinstance(resp_dict.get("message"), dict):
        msg = resp_dict["message"]
        c = msg.get("content")
        t = msg.get("thinking")
        if isinstance(c, str) and c.strip():
            return c
        if isinstance(t, str) and t.strip():
            return t
        if isinstance(c, str):
            return c
    try:
        return json.dumps(resp_dict) if resp_dict else ""
    except Exception:
        return str(resp_dict)


def _shape(raw: str) -> str:
    """Classify the JSON shape of a raw response for the Decision-46 question."""
    try:
        d = json.loads(raw)
    except Exception:
        return "UNPARSEABLE"
    if not isinstance(d, dict):
        return "NON_OBJECT"
    f = d.get("found", "<<missing>>")
    v = d.get("value", "<<missing>>")
    if v == "<<missing>>":
        v_repr = "<<missing>>"
    elif v is None:
        v_repr = "null"
    else:
        v_repr = "value"
    return f"found={f!r}, value={v_repr}"


def run_pair(conn, lclient: LoggingClient, request, hits) -> list[dict]:
    """Repeat resolve_cell up to CAP times; capture each sweep's outcome.
    Early-exit once we have >=1 malfunction AND >=1 clean completion."""
    results: list[dict] = []
    for i in range(CAP):
        lclient.reset()
        try:
            cell = resolve_cell(
                request, hits, conn=conn, client=lclient,
                gemma_model=GEMMA_MODEL, qwen_model=QWEN_MODEL,
            )
            results.append({
                "sweep": i, "malfunction": False,
                "state": cell.state, "value": cell.value,
            })
        except CellMalfunction as cm:
            raw = _extract_raw(lclient.log[-1][1]) if lclient.log else ""
            results.append({
                "sweep": i, "malfunction": True,
                "error": cm.error, "engine": cm.engine,
                "filename": cm.filename, "page_number": cm.page_number,
                "snippet_id": cm.snippet_id, "raw": raw,
            })
        n_malf = sum(1 for r in results if r["malfunction"])
        n_clean = sum(1 for r in results if not r["malfunction"])
        if n_malf >= 1 and n_clean >= 1:
            break
    return results


def report_pair(m: Malf, results: list[dict]) -> int:
    n = len(results)
    malfs = [r for r in results if r["malfunction"]]
    cleans = [r for r in results if not r["malfunction"]]
    m_ct = len(malfs)

    if m_ct == 0:
        label = "TRANSIENT"
    elif not cleans:
        label = "CAPTURED (consistent)"
    else:
        label = "MIXED (intermittent)"

    print(f"\n{'='*74}\n{m.question_id}  k={m.k}   -> {label}   ({m_ct}/{n} sweeps malfunctioned)")
    if m.orient_page or m.orient_engine:
        print(f"  live-recorded halt: {m.orient_engine} @ {m.orient_page}"
              f"  err={m.orient_error!r}   (orientation only)")

    if cleans:
        states = Counter((r["state"], r.get("value")) for r in cleans)
        print(f"  clean completions ({len(cleans)}): "
              + ", ".join(f"{st}={val!r}x{c}" for (st, val), c in states.items()))

    if malfs:
        dist = Counter((r["engine"], r["filename"], r["page_number"]) for r in malfs)
        print("  malfunction halts by (engine, page):")
        for (eng, fn, pg), c in sorted(dist.items()):
            print(f"    {eng:6s} {fn} p{pg}  x{c}")
        shapes = Counter(_shape(r["raw"]) for r in malfs)
        print(f"  raw JSON shapes: {dict(shapes)}")
        for raw in list({r["raw"] for r in malfs})[:3]:
            print(f"    raw: {raw!r}")

    return m_ct


def main() -> None:
    malfs = read_malfunctions(REPORT_PATH)
    if not malfs:
        print(f"No malfunctioning pairs found in {REPORT_PATH}. Nothing to do.")
        sys.exit(2)
    print(f"Malfunctioning pairs from 3D-2 report: "
          f"{[(m.question_id, m.k) for m in malfs]}")

    gt = json.loads(GT_PATH.read_text(encoding="utf-8"))
    req_by_id = {it.question_id: it.request for it in build_run_plan(gt, company=COMPANY)}

    # read-only w.r.t. real corpus/evidence: work on a temp copy
    tmp_dir = Path(tempfile.mkdtemp())
    tmp_db = tmp_dir / "corpus_diag.db"
    shutil.copy(CORPUS_DB, tmp_db)
    conn = sqlite3.connect(str(tmp_db))
    load_seed(conn, str(SEED_PATH))  # same pinned seed the live run used

    lclient = LoggingClient(OllamaClient())
    grand = 0
    try:
        for m in malfs:
            request = req_by_id.get(m.question_id)
            if request is None:
                print(f"\n[skip] {m.question_id}: not in build_run_plan output")
                continue
            hits = [_Hit(sid) for sid in m.hits]
            results = run_pair(conn, lclient, request, hits)
            grand += report_pair(m, results)
    finally:
        conn.close()

    print(f"\n{'='*74}\nTOTAL malfunctions captured across all pairs: {grand}")
    if grand == 0:
        print("INCONCLUSIVE: zero reproductions under "
              f"{CAP} sweeps/pair. Decision 46 must NOT be settled on this run "
              "alone — non-reproduction is itself evidence (rare/transient), not "
              "a licence to proceed. Raise CAP or record TRANSIENT as the finding.")


if __name__ == "__main__":
    main()
