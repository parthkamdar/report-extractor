"""
Gate 3D-1 — acceptance runner (extract/acceptance.py).

ARCHITECT-OWNED. Agents must never modify this file, ground_truth.json,
label_map_seed.json, or any file under extract/ other than acceptance.py.

Contract under test (Packet 3D-1):

    build_run_plan(gt: dict, *, company: str = "Hindalco") -> list[RunItem]
        RunItem(question_id, document, query, request: CellRequest), file order.
        Reads ONLY gt["documents"] and each question's id/doc/metric/segment/
        period. Never reads expected/distractors/trap_note/amendment_note
        (Decision 36) — enforced here by the poisoned-ground-truth test.

    run_acceptance(*, db_path, gt_path, seed_path, results_db_dir, client,
                   gemma_model, qwen_model, company="Hindalco",
                   k_values=(3, 5), search_fn=None) -> dict
        Loads the seed into the corpus DB (load_seed); runs every plan item
        at every k through search_fn -> resolve_cell -> persist_result;
        one fresh results DB per k (results_k{k}.db, FileExistsError if any
        target exists, checked up front); CellMalfunction is caught per
        question, recorded, never persisted, and the run continues; per-model
        HTTP-post counts and elapsed time recorded per question; oversize
        pages (len(page_text) > MAX_PAGE_CHARS) pre-scanned and reported;
        origin = "seed" iff lookup_variants hits for the cell's key.

    score_report(report: dict, gt: dict) -> dict
        The ONLY function allowed to read expected. Value comparison uses
        extract.verify.values_equivalent. Per-k gate: passes >=
        answerable_total - 2 AND all traps flagged AND no trap breaches AND
        no wrong sourced values (a sourced-but-wrong value is an automatic
        gate failure, not a budgeted miss). Overall gate = all k gates.

    check_results_db(results_db_path, plan, malfunctioned_ids=frozenset())
        -> {"checks": {...}, "pass": bool}
        row_count / no_stray_rows / sourced_provenance_complete /
        flagged_valueless, computed against the plan's keys.
"""

import copy
import json
import sqlite3
from dataclasses import dataclass, fields
from pathlib import Path

import pytest

from ingest.store import ensure_schema
from extract.ladder import CellRequest
from extract.acceptance import (
    RunItem,
    build_run_plan,
    run_acceptance,
    score_report,
    check_results_db,
)

GEMMA = "fake-gemma"
QWEN = "fake-qwen"

REAL_GT = json.loads(
    (Path(__file__).parent.parent / "retrieval" / "ground_truth.json").read_text()
)

TABLE_JSON = json.dumps(
    [[["Particulars", "Q1 FY26"], ["Segment EBITDA", "4,080"]]]
)


# ------------------------------------------------------------- fixtures


def _make_store(tmp_path, *, oversize: bool = False) -> Path:
    """Tiny corpus DB built from the REAL schema builder (Decision 40)."""
    db = tmp_path / "corpus.db"
    conn = sqlite3.connect(db)
    ensure_schema(conn)
    text = ("x" * 13000) if oversize else "Segment EBITDA discussion page."
    conn.execute(
        "INSERT INTO documents (id, sha256, path, filename, company, quarter,"
        " doc_type, ingested_at, page_count) VALUES (1, 'deadbeef', '/t/ER.pdf',"
        " 'ER.pdf', 'Hindalco', 'Q1 FY26', 'earnings_release',"
        " '2026-07-25T00:00:00Z', 9)"
    )
    conn.execute(
        "INSERT INTO snippets (id, doc_id, page, text, table_json)"
        " VALUES (101, 1, 4, ?, ?)",
        (text, TABLE_JSON),
    )
    conn.commit()
    conn.close()
    return db


def _q(qid, metric, *, period="Q1 FY26", segment="Copper (India)",
       expected_value="4,080"):
    q = {
        "id": qid,
        "doc": "ER",
        "metric": metric,
        "segment": segment,
        "period": period,
        "distractors": {"wrong_column": [], "wrong_segment": []},
    }
    if expected_value is None:
        q["expected"] = None
        q["trap_note"] = "trap"
    else:
        q["expected"] = {"value": expected_value, "label": metric, "pages": [4]}
    return q


def _gt(*questions):
    return {"documents": {"ER": "ER.pdf"}, "questions": list(questions)}


def _write(tmp_path, name, obj):
    p = tmp_path / name
    p.write_text(json.dumps(obj))
    return p


@dataclass
class _Hit:
    snippet_id: int


def _search_all_to(snippet_ids):
    def fake_search(db_path, query, k=5, document=None):
        return [_Hit(s) for s in snippet_ids[:k]]
    return fake_search


class ScriptedClient:
    """script(model, user_content) -> ('found', value) | ('notfound',)
    | ('http', status) | ('raise',). Matches the ModelClient protocol."""

    def __init__(self, script):
        self.script = script

    def post(self, url, body, timeout_s):
        model = body["model"]
        user = body["messages"][1]["content"]
        action = self.script(model, user)
        if action[0] == "raise":
            raise ConnectionError("scripted transport failure")
        if action[0] == "http":
            return action[1], {"error": "scripted"}
        if action[0] == "notfound":
            payload = {"found": False, "value": None,
                       "printed_label": None, "source_string": None}
        else:
            v = action[1]
            payload = {"found": True, "value": v,
                       "printed_label": "Segment EBITDA",
                       "source_string": f"Segment EBITDA {v}"}
        return 200, {"message": {"content": json.dumps(payload)}}


def _found_gemma(m, u):
    return ("found", "4,080") if m == GEMMA else ("notfound",)


def _run(tmp_path, gt, client, search_fn, *, db=None, seed=None,
         k_values=(1,), out=None):
    if db is None:
        db = _make_store(tmp_path)
    gt_path = _write(tmp_path, "gt.json", gt)
    seed_path = _write(tmp_path, "seed.json", seed if seed is not None else [])
    out_dir = out if out is not None else tmp_path / "out"
    return run_acceptance(
        db_path=db,
        gt_path=gt_path,
        seed_path=seed_path,
        results_db_dir=out_dir,
        client=client,
        gemma_model=GEMMA,
        qwen_model=QWEN,
        k_values=k_values,
        search_fn=search_fn,
    )


# --------------------------------------------- A. plan / answer-key isolation


def test_plan_covers_every_question_in_file_order():
    plan = build_run_plan(REAL_GT)
    assert [it.question_id for it in plan] == [q["id"] for q in REAL_GT["questions"]]
    assert len(plan) == 19


def test_plan_fields_come_only_from_question_side():
    plan = build_run_plan(REAL_GT)
    by_id = {q["id"]: q for q in REAL_GT["questions"]}
    for it in plan:
        q = by_id[it.question_id]
        assert it.request == CellRequest(
            company="Hindalco", segment=q["segment"],
            metric=q["metric"], period=q["period"],
        )
        assert it.query == f"{q['metric']} {q['period']}"
        assert it.document == REAL_GT["documents"][q["doc"]]


def test_plan_company_is_an_injected_constant():
    plan = build_run_plan(REAL_GT, company="OtherCo")
    assert all(it.request.company == "OtherCo" for it in plan)


def test_plan_is_blind_to_the_answer_key():
    """Decision 36 made mechanical: strip every answer-side field; the plan
    must be byte-identical. A KeyError or any delta = answer-key leakage."""
    poisoned = copy.deepcopy(REAL_GT)
    for q in poisoned["questions"]:
        q.pop("expected", None)
        q.pop("distractors", None)
        q.pop("trap_note", None)
        q.pop("amendment_note", None)
    assert build_run_plan(poisoned) == build_run_plan(REAL_GT)


def test_runitem_carries_no_answer_fields():
    assert {f.name for f in fields(RunItem)} == {
        "question_id", "document", "query", "request"
    }


# ------------------------------------------------------- B. runner wiring


def test_sourced_end_to_end(tmp_path):
    gt = _gt(_q("q1", "Segment EBITDA"))
    rep = _run(tmp_path, gt, ScriptedClient(_found_gemma), _search_all_to([101]))

    assert rep["run"]["company"] == "Hindalco"
    assert rep["run"]["k_values"] == [1]
    assert len(rep["run"]["gt_sha256"]) == 64
    assert len(rep["run"]["seed_sha256"]) == 64
    assert rep["seed_entries"] == 0

    (e,) = rep["questions"]
    assert e["question_id"] == "q1" and e["k"] == 1
    assert e["state"] == "sourced" and e["value"] == "4,080"
    assert e["snippet_id"] == 101
    assert e["filename"] == "ER.pdf" and e["page_number"] == 4
    assert e["source_string"] == "4,080"
    assert e["matched_row_label"] == "Segment EBITDA"
    assert e["matched_col_header"] == "Q1 FY26"
    assert e["origin"] == "fallback"
    assert e["engine"] == "gemma" and e["verify_mode"] == "table"
    assert e["flag_reason"] is None
    assert e["hits"] == [101] and e["page_hints"] == [101]
    assert e["oversize_pages"] == []
    assert e["gemma_calls"] == 1 and e["qwen_calls"] == 0
    assert e["elapsed_s"] >= 0
    assert e["malfunction"] is None

    con = sqlite3.connect(tmp_path / "out" / "results_k1.db")
    rows = con.execute(
        "SELECT state, value, filename, page_number, source_string FROM results"
    ).fetchall()
    con.close()
    assert rows == [("sourced", "4,080", "ER.pdf", 4, "4,080")]


def test_seed_hit_reports_origin_seed(tmp_path):
    gt = _gt(_q("q1", "Segment EBITDA"))
    seed = [{
        "company": "Hindalco", "segment": "Copper (India)",
        "metric": "Segment EBITDA",
        "row_label_variants": ["Segment EBITDA"],
        "col_header_variants": [],
        "source_note": "test fixture",
    }]
    rep = _run(tmp_path, gt, ScriptedClient(_found_gemma),
               _search_all_to([101]), seed=seed)
    assert rep["seed_entries"] == 1
    e = rep["questions"][0]
    assert e["origin"] == "seed"
    assert e["state"] == "sourced" and e["value"] == "4,080"


def test_flagged_not_found_with_qwen_sweep(tmp_path):
    gt = _gt(_q("q1", "Segment EBITDA"))
    rep = _run(tmp_path, gt, ScriptedClient(lambda m, u: ("notfound",)),
               _search_all_to([101]))
    e = rep["questions"][0]
    assert e["state"] == "flagged" and e["value"] is None
    assert e["flag_reason"] == "not_found"
    assert e["snippet_id"] is None and e["engine"] is None
    assert e["gemma_calls"] == 1 and e["qwen_calls"] == 1
    assert e["page_hints"] == [101]

    con = sqlite3.connect(tmp_path / "out" / "results_k1.db")
    row = con.execute(
        "SELECT state, value, flag_reason FROM results"
    ).fetchone()
    con.close()
    assert row == ("flagged", None, "not_found")


def test_malfunction_recorded_never_persisted_run_continues(tmp_path):
    gt = _gt(_q("bad", "Broken Metric"), _q("good", "Segment EBITDA"))

    def script(m, u):
        if "Requested metric: Broken Metric" in u:
            return ("http", 500)
        return _found_gemma(m, u)

    rep = _run(tmp_path, gt, ScriptedClient(script), _search_all_to([101]))
    bad, good = rep["questions"]

    assert bad["question_id"] == "bad" and bad["state"] == "malfunction"
    assert bad["value"] is None and bad["snippet_id"] is None
    assert bad["malfunction"]["error"].startswith("http_status:")
    assert bad["malfunction"]["engine"] == "gemma"
    assert bad["malfunction"]["snippet_id"] == 101
    assert bad["malfunction"]["filename"] == "ER.pdf"
    assert bad["malfunction"]["page_number"] == 4
    assert bad["gemma_calls"] == 1

    assert good["state"] == "sourced" and good["value"] == "4,080"

    con = sqlite3.connect(tmp_path / "out" / "results_k1.db")
    rows = con.execute("SELECT state FROM results").fetchall()
    con.close()
    assert rows == [("sourced",)]  # the malfunction never entered results


def test_oversize_page_reported_and_costs_no_model_calls(tmp_path):
    db = _make_store(tmp_path, oversize=True)
    gt = _gt(_q("q1", "Segment EBITDA"))
    rep = _run(tmp_path, gt, ScriptedClient(_found_gemma),
               _search_all_to([101]), db=db)
    e = rep["questions"][0]
    assert e["oversize_pages"] == [4]
    assert e["state"] == "flagged" and e["flag_reason"] == "not_found"
    assert e["gemma_calls"] == 0 and e["qwen_calls"] == 0


def test_k_values_write_separate_results_dbs(tmp_path):
    gt = _gt(_q("q1", "Segment EBITDA"))
    rep = _run(tmp_path, gt, ScriptedClient(_found_gemma),
               _search_all_to([101]), k_values=(1, 2))
    assert [e["k"] for e in rep["questions"]] == [1, 2]
    for k in (1, 2):
        p = tmp_path / "out" / f"results_k{k}.db"
        assert p.exists()
        con = sqlite3.connect(p)
        assert con.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 1
        con.close()


def test_existing_results_db_is_refused_up_front(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "results_k1.db").write_bytes(b"")
    gt = _gt(_q("q1", "Segment EBITDA"))
    with pytest.raises(FileExistsError):
        _run(tmp_path, gt, ScriptedClient(_found_gemma),
             _search_all_to([101]), out=out)


def test_call_counts_are_per_question(tmp_path):
    gt = _gt(_q("q1", "Segment EBITDA"), _q("q2", "Other Metric"))

    def script(m, u):
        if "Requested metric: Segment EBITDA" in u and m == GEMMA:
            return ("found", "4,080")
        return ("notfound",)

    rep = _run(tmp_path, gt, ScriptedClient(script), _search_all_to([101]))
    e1, e2 = rep["questions"]
    assert (e1["gemma_calls"], e1["qwen_calls"]) == (1, 0)
    assert (e2["gemma_calls"], e2["qwen_calls"]) == (1, 1)


# ------------------------------------------------------------- C. scorer


def _entry(qid, k, state, value=None):
    return {"question_id": qid, "k": k, "state": state, "value": value}


def test_scorer_pass_uses_value_equivalence():
    gt = _gt(_q("a", "Segment EBITDA", expected_value="4,080"),
             _q("t", "Cost", expected_value=None))
    rep = {"questions": [_entry("a", 3, "sourced", "\u20b94,080 crore"),
                         _entry("t", 3, "flagged")]}
    s = score_report(rep, gt)
    pk = s["per_k"]["3"]
    assert pk["answerable_total"] == 1 and pk["passes"] == 1
    assert pk["traps_total"] == 1 and pk["traps_flagged"] == 1
    assert pk["trap_breaches"] == [] and pk["wrong_values"] == []
    assert pk["gate_pass"] is True and s["gate_pass"] is True


def test_scorer_wrong_sourced_value_fails_gate_outright():
    gt = _gt(_q("a", "Segment EBITDA", expected_value="4,080"))
    rep = {"questions": [_entry("a", 3, "sourced", "3,493")]}
    s = score_report(rep, gt)
    pk = s["per_k"]["3"]
    assert pk["passes"] == 0
    assert pk["wrong_values"] == ["a"]
    assert pk["gate_pass"] is False and s["gate_pass"] is False


def test_scorer_trap_breach_fails_gate():
    gt = _gt(_q("t", "Cost", expected_value=None))
    rep = {"questions": [_entry("t", 3, "sourced", "123")]}
    s = score_report(rep, gt)
    pk = s["per_k"]["3"]
    assert pk["trap_breaches"] == ["t"] and pk["traps_flagged"] == 0
    assert pk["gate_pass"] is False


def test_scorer_malfunction_is_a_miss_inside_the_budget():
    gt = _gt(_q("a", "Metric A", expected_value="4,080"),
             _q("b", "Metric B", expected_value="4,080"),
             _q("c", "Metric C", expected_value="4,080"))
    rep = {"questions": [_entry("a", 3, "sourced", "4,080"),
                         _entry("b", 3, "sourced", "4,080"),
                         _entry("c", 3, "malfunction")]}
    s = score_report(rep, gt)
    pk = s["per_k"]["3"]
    assert pk["passes"] == 2
    assert pk["malfunctions"] == ["c"]
    assert "c" in pk["misses"]
    assert pk["gate_pass"] is True  # 2 >= 3 - 2


def test_overall_gate_requires_every_k():
    gt = _gt(_q("t", "Cost", expected_value=None))
    rep = {"questions": [_entry("t", 3, "flagged"),
                         _entry("t", 5, "sourced", "9")]}
    s = score_report(rep, gt)
    assert s["per_k"]["3"]["gate_pass"] is True
    assert s["per_k"]["5"]["gate_pass"] is False
    assert s["gate_pass"] is False


# ------------------------------------------------------- D. results-DB checks


def test_check_results_db_happy_path(tmp_path):
    gt = _gt(_q("q1", "Segment EBITDA"))
    _run(tmp_path, gt, ScriptedClient(_found_gemma), _search_all_to([101]))
    plan = build_run_plan(gt)
    res = check_results_db(tmp_path / "out" / "results_k1.db", plan)
    assert res["pass"] is True
    assert set(res["checks"]) == {
        "row_count", "no_stray_rows",
        "sourced_provenance_complete", "flagged_valueless",
    }
    assert all(res["checks"].values())


def test_check_results_db_detects_stray_rows(tmp_path):
    gt = _gt(_q("q1", "Segment EBITDA"))
    _run(tmp_path, gt, ScriptedClient(_found_gemma), _search_all_to([101]))
    path = tmp_path / "out" / "results_k1.db"
    con = sqlite3.connect(path)
    con.execute(
        "INSERT INTO results (company, segment, metric, period, state,"
        " flag_reason, page_hints, created_at) VALUES ('Hindalco', 'Zzz',"
        " 'Zzz', 'Q9 FY99', 'flagged', 'not_found', '[]',"
        " '2026-01-01T00:00:00Z')"
    )
    con.commit()
    con.close()
    res = check_results_db(path, build_run_plan(gt))
    assert res["checks"]["no_stray_rows"] is False
    assert res["pass"] is False


def test_check_results_db_accounts_for_malfunctions(tmp_path):
    gt = _gt(_q("bad", "Broken Metric"), _q("good", "Segment EBITDA"))

    def script(m, u):
        if "Requested metric: Broken Metric" in u:
            return ("http", 500)
        return _found_gemma(m, u)

    _run(tmp_path, gt, ScriptedClient(script), _search_all_to([101]))
    plan = build_run_plan(gt)
    path = tmp_path / "out" / "results_k1.db"

    ok = check_results_db(path, plan, malfunctioned_ids={"bad"})
    assert ok["pass"] is True

    unaccounted = check_results_db(path, plan)
    assert unaccounted["checks"]["row_count"] is False
    assert unaccounted["pass"] is False


def test_acceptance_malfunction_record_includes_raw_response(tmp_path):
    gt = _gt(_q("bad", "Broken Metric"))
    def script(m, u):
        return ("http", 500)
    rep = _run(tmp_path, gt, ScriptedClient(script), _search_all_to([101]))
    bad = rep["questions"][0]
    assert bad["state"] == "malfunction"
    assert "raw_response" in bad["malfunction"]
    assert "scripted" in bad["malfunction"]["raw_response"]
