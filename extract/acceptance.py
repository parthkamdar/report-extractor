"""extract/acceptance.py — acceptance runner for report extraction (Packet 3D-1)"""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

import click

from extract.extract import MAX_PAGE_CHARS, ModelClient
from extract.ladder import (
    CellMalfunction,
    CellRequest,
    CellResult,
    load_page,
    load_seed,
    lookup_variants,
    persist_result,
    resolve_cell,
)
from extract.verify import values_equivalent


@dataclass(frozen=True)
class RunItem:
    question_id: str
    document: str  # filename, e.g. "ER-May26.pdf"
    query: str  # f"{metric} {period}" (Phase-2 proven pattern)
    request: CellRequest  # company injected


def build_run_plan(gt: dict, *, company: str = "Hindalco") -> List[RunItem]:
    """Build run plan from ground truth JSON dict.

    Decision 36: Reads ONLY gt['documents'] and each question's id, doc, metric,
    segment, period. Never reads expected, distractors, trap_note, or amendment_note.
    """
    docs = gt["documents"]
    plan = []
    for q in gt["questions"]:
        qid = q["id"]
        doc_key = q["doc"]
        document = docs[doc_key]
        metric = q["metric"]
        segment = q["segment"]
        period = q["period"]
        query = f"{metric} {period}"
        request = CellRequest(
            company=company, segment=segment, metric=metric, period=period
        )
        plan.append(
            RunItem(
                question_id=qid, document=document, query=query, request=request
            )
        )
    return plan


class CountingClient:
    """Internal client wrapper counting post invocations per model."""

    def __init__(self, inner_client: ModelClient):
        self.inner_client = inner_client
        self.counts: Dict[str, int] = {}

    def post(self, url: str, body: dict, timeout_s: float) -> Tuple[int, dict]:
        model = body.get("model")
        if model:
            self.counts[model] = self.counts.get(model, 0) + 1
        return self.inner_client.post(url, body, timeout_s)


def run_acceptance(
    *,
    db_path: Path,
    gt_path: Path,
    seed_path: Path,
    results_db_dir: Path,
    client: ModelClient,
    gemma_model: str,
    qwen_model: str,
    company: str = "Hindalco",
    k_values: Tuple[int, ...] = (3, 5),
    search_fn: Optional[Callable[..., Any]] = None,
) -> dict:
    """Run end-to-end acceptance runner over plan and k values."""
    db_path = Path(db_path)
    gt_path = Path(gt_path)
    seed_path = Path(seed_path)
    results_db_dir = Path(results_db_dir)

    gt_bytes = gt_path.read_bytes()
    gt_sha256 = hashlib.sha256(gt_bytes).hexdigest()
    gt = json.loads(gt_bytes.decode("utf-8"))

    seed_bytes = seed_path.read_bytes()
    seed_sha256 = hashlib.sha256(seed_bytes).hexdigest()

    plan = build_run_plan(gt, company=company)

    # Refuse to overwrite evidence up front
    target_paths = [results_db_dir / f"results_k{k}.db" for k in k_values]
    for target in target_paths:
        if target.exists():
            raise FileExistsError(f"Target results DB already exists: {target}")

    results_db_dir.mkdir(parents=True, exist_ok=True)

    # Corpus DB connection & seed load
    corpus_conn = sqlite3.connect(db_path)
    try:
        seed_entries = load_seed(corpus_conn, str(seed_path))

        if search_fn is None:
            import retrieval.search

            search_fn = retrieval.search.search

        counting_client = CountingClient(client)

        try:
            repo_sha: Optional[str] = (
                subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], stderr=subprocess.DEVNULL
                )
                .decode("utf-8")
                .strip()
            )
        except Exception:
            repo_sha = None

        started_at = datetime.now(timezone.utc).isoformat()
        report_questions: List[dict] = []

        for k in k_values:
            res_db_path = results_db_dir / f"results_k{k}.db"
            results_conn = sqlite3.connect(res_db_path)
            try:
                for item in plan:
                    lv = lookup_variants(
                        corpus_conn,
                        item.request.company,
                        item.request.segment,
                        item.request.metric,
                    )
                    origin = "seed" if lv is not None else "fallback"

                    hits = search_fn(
                        db_path, item.query, k=k, document=item.document
                    )

                    oversize_pages: List[int] = []
                    for hit in hits:
                        page = load_page(corpus_conn, hit.snippet_id)
                        if len(page.page_text) > MAX_PAGE_CHARS:
                            if page.page_number not in oversize_pages:
                                oversize_pages.append(page.page_number)

                    start_gemma = counting_client.counts.get(gemma_model, 0)
                    start_qwen = counting_client.counts.get(qwen_model, 0)
                    t0 = time.perf_counter()

                    cell_res: Optional[CellResult] = None
                    malfunction_dict: Optional[dict] = None

                    try:
                        cell_res = resolve_cell(
                            item.request,
                            hits,
                            conn=corpus_conn,
                            client=counting_client,
                            gemma_model=gemma_model,
                            qwen_model=qwen_model,
                        )
                    except CellMalfunction as cm:
                        malfunction_dict = {
                            "error": cm.error,
                            "snippet_id": cm.snippet_id,
                            "filename": cm.filename,
                            "page_number": cm.page_number,
                            "engine": cm.engine,
                            "raw_response": cm.raw_response,
                        }

                    elapsed_s = time.perf_counter() - t0
                    gemma_calls = (
                        counting_client.counts.get(gemma_model, 0)
                        - start_gemma
                    )
                    qwen_calls = (
                        counting_client.counts.get(qwen_model, 0) - start_qwen
                    )

                    hit_ids = [h.snippet_id for h in hits]

                    if malfunction_dict is not None:
                        entry = {
                            "question_id": item.question_id,
                            "k": k,
                            "origin": origin,
                            "state": "malfunction",
                            "value": None,
                            "snippet_id": None,
                            "filename": None,
                            "page_number": None,
                            "source_string": None,
                            "matched_row_label": None,
                            "matched_col_header": None,
                            "engine": None,
                            "verify_mode": None,
                            "flag_reason": None,
                            "hits": hit_ids,
                            "page_hints": [],
                            "oversize_pages": oversize_pages,
                            "gemma_calls": gemma_calls,
                            "qwen_calls": qwen_calls,
                            "elapsed_s": elapsed_s,
                            "malfunction": malfunction_dict,
                        }
                    else:
                        assert cell_res is not None
                        persist_result(results_conn, item.request, cell_res)
                        entry = {
                            "question_id": item.question_id,
                            "k": k,
                            "origin": origin,
                            "state": cell_res.state,
                            "value": cell_res.value,
                            "snippet_id": cell_res.snippet_id,
                            "filename": cell_res.filename,
                            "page_number": cell_res.page_number,
                            "source_string": cell_res.source_string,
                            "matched_row_label": cell_res.matched_row_label,
                            "matched_col_header": cell_res.matched_col_header,
                            "engine": cell_res.engine,
                            "verify_mode": cell_res.verify_mode,
                            "flag_reason": cell_res.flag_reason,
                            "hits": hit_ids,
                            "page_hints": list(cell_res.page_hints),
                            "oversize_pages": oversize_pages,
                            "gemma_calls": gemma_calls,
                            "qwen_calls": qwen_calls,
                            "elapsed_s": elapsed_s,
                            "malfunction": None,
                        }

                    report_questions.append(entry)
                    print(
                        f"[{item.question_id}] k={k} state={entry['state']} val={entry['value']} "
                        f"eng={entry['engine']} calls(g={gemma_calls},q={qwen_calls}) "
                        f"elapsed={elapsed_s:.2f}s",
                        flush=True,
                    )
            finally:
                results_conn.close()

        return {
            "run": {
                "started_at": started_at,
                "company": company,
                "gemma_model": gemma_model,
                "qwen_model": qwen_model,
                "k_values": list(k_values),
                "db_path": str(db_path),
                "gt_path": str(gt_path),
                "seed_path": str(seed_path),
                "gt_sha256": gt_sha256,
                "seed_sha256": seed_sha256,
                "repo_sha": repo_sha,
            },
            "seed_entries": seed_entries,
            "questions": report_questions,
        }
    finally:
        corpus_conn.close()


def score_report(report: dict, gt: dict) -> dict:
    """Score acceptance report against ground truth."""
    gt_by_id = {q["id"]: q for q in gt.get("questions", [])}

    entries_by_k: Dict[str, List[dict]] = {}
    for entry in report.get("questions", []):
        k_str = str(entry["k"])
        entries_by_k.setdefault(k_str, []).append(entry)

    per_k: Dict[str, dict] = {}
    overall_gate_pass = True if entries_by_k else False

    for k_str, k_entries in entries_by_k.items():
        answerable_total = 0
        passes = 0
        misses: List[str] = []
        wrong_values: List[str] = []
        traps_total = 0
        traps_flagged = 0
        trap_breaches: List[str] = []
        malfunctions: List[str] = []

        for entry in k_entries:
            qid = entry["question_id"]
            gt_q = gt_by_id.get(qid, {})
            expected = gt_q.get("expected")
            state = entry["state"]
            val = entry.get("value")

            if state == "malfunction":
                malfunctions.append(qid)

            if expected is None:
                traps_total += 1
                if state == "flagged":
                    traps_flagged += 1
                elif state == "sourced":
                    trap_breaches.append(qid)
            else:
                answerable_total += 1
                exp_val = expected.get("value")
                if (
                    state == "sourced"
                    and val is not None
                    and values_equivalent(val, exp_val)
                ):
                    passes += 1
                else:
                    misses.append(qid)
                    if state == "sourced":
                        wrong_values.append(qid)

        k_gate_pass = (
            (passes >= answerable_total - 2)
            and (traps_flagged == traps_total)
            and (len(trap_breaches) == 0)
            and (len(wrong_values) == 0)
        )

        if not k_gate_pass:
            overall_gate_pass = False

        per_k[k_str] = {
            "answerable_total": answerable_total,
            "passes": passes,
            "misses": misses,
            "wrong_values": wrong_values,
            "traps_total": traps_total,
            "traps_flagged": traps_flagged,
            "trap_breaches": trap_breaches,
            "malfunctions": malfunctions,
            "gate_pass": k_gate_pass,
        }

    return {
        "per_k": per_k,
        "gate_pass": overall_gate_pass,
    }


def check_results_db(
    results_db_path: Path, plan: List[RunItem], malfunctioned_ids: Set[str] = frozenset()
) -> dict:
    """Run SQL checks against a results DB."""
    results_db_path = Path(results_db_path)
    conn = sqlite3.connect(results_db_path)
    try:
        cursor = conn.cursor()

        cursor.execute("SELECT COUNT(*) FROM results")
        total_rows = cursor.fetchone()[0]
        expected_rows = sum(
            1 for it in plan if it.question_id not in malfunctioned_ids
        )
        row_count_ok = total_rows == expected_rows

        plan_keys = {
            (
                it.request.company,
                it.request.segment,
                it.request.metric,
                it.request.period,
            )
            for it in plan
        }
        cursor.execute("SELECT company, segment, metric, period FROM results")
        rows = cursor.fetchall()
        no_stray_rows_ok = all(
            (r[0], r[1], r[2], r[3]) in plan_keys for r in rows
        )

        cursor.execute(
            "SELECT COUNT(*) FROM results WHERE state = 'sourced' AND "
            "(value IS NULL OR source_string IS NULL OR filename IS NULL OR page_number IS NULL)"
        )
        bad_sourced = cursor.fetchone()[0]
        sourced_provenance_ok = bad_sourced == 0

        cursor.execute(
            "SELECT COUNT(*) FROM results WHERE state = 'flagged' AND "
            "(value IS NOT NULL OR flag_reason IS NULL)"
        )
        bad_flagged = cursor.fetchone()[0]
        flagged_valueless_ok = bad_flagged == 0

        checks = {
            "row_count": row_count_ok,
            "no_stray_rows": no_stray_rows_ok,
            "sourced_provenance_complete": sourced_provenance_ok,
            "flagged_valueless": flagged_valueless_ok,
        }

        return {
            "checks": checks,
            "pass": all(checks.values()),
        }
    finally:
        conn.close()


@click.command()
@click.option(
    "--db", required=True, type=click.Path(exists=True), help="Corpus DB path"
)
@click.option(
    "--gt",
    required=True,
    type=click.Path(exists=True),
    help="Ground truth JSON path",
)
@click.option(
    "--seed",
    required=True,
    type=click.Path(exists=True),
    help="Label map seed JSON path",
)
@click.option(
    "--out", required=True, type=click.Path(), help="Output directory path"
)
@click.option("--gemma", default="gemma4:26b", help="Gemma model name")
@click.option("--qwen", default="qwen3.6:27b", help="Qwen model name")
@click.option("--company", default="Hindalco", help="Company name")
@click.option(
    "--k",
    "k_values",
    multiple=True,
    type=int,
    default=(3, 5),
    help="Retrieval k values",
)
def main(db, gt, seed, out, gemma, qwen, company, k_values):
    from extract.client import OllamaClient

    out_dir = Path(out)
    client = OllamaClient()

    report = run_acceptance(
        db_path=Path(db),
        gt_path=Path(gt),
        seed_path=Path(seed),
        results_db_dir=out_dir,
        client=client,
        gemma_model=gemma,
        qwen_model=qwen,
        company=company,
        k_values=tuple(k_values),
    )

    gt_dict = json.loads(Path(gt).read_text(encoding="utf-8"))
    scored = score_report(report, gt_dict)

    plan = build_run_plan(gt_dict, company=company)
    checks_by_k = {}
    for kv in k_values:
        malfunctioned_ids = {
            q["question_id"]
            for q in report["questions"]
            if q["k"] == kv and q["state"] == "malfunction"
        }
        res_db = out_dir / f"results_k{kv}.db"
        checks_by_k[str(kv)] = check_results_db(
            res_db, plan, malfunctioned_ids=malfunctioned_ids
        )

    (out_dir / "report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    (out_dir / "scored.json").write_text(
        json.dumps(scored, indent=2), encoding="utf-8"
    )
    (out_dir / "checks.json").write_text(
        json.dumps(checks_by_k, indent=2), encoding="utf-8"
    )

    print("=== Acceptance Run Complete ===")
    print(f"Gate Pass: {scored['gate_pass']}")
    for k_str, res in scored["per_k"].items():
        print(
            f"  k={k_str}: pass={res['gate_pass']}, passes={res['passes']}/{res['answerable_total']}, "
            f"misses={len(res['misses'])}, wrong={len(res['wrong_values'])}, "
            f"traps_flagged={res['traps_flagged']}/{res['traps_total']}, "
            f"breaches={len(res['trap_breaches'])}, malfunctions={len(res['malfunctions'])}"
        )


if __name__ == "__main__":
    main()
