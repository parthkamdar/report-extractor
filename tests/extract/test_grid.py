"""tests/extract/test_grid.py — acceptance for PACKET-4A (grid driver + cache).

Architect-owned. The agent implements extract/grid.py to pass these; the agent
does not modify this file (Decision 17/25/29).

No live model, no Ollama, no network: a scripted fake ModelClient drives locate()
through the real extract/verify/ladder path, and a fake search_fn supplies hits.
The corpus DB is built from the REAL store schema (ingest.store.ensure_schema plus
the real insert helpers) — never a hand-rolled schema (Decision 40).

Fake responses are kept in the unambiguous FOUND / NOT_FOUND / malformed region,
clear of the 3a inconsistent-recovery path, so the tests are robust to the exact
extract.py version on disk.
"""
import dataclasses
import inspect
import json
import sqlite3

import pytest

from extract.grid import GridSpec, build_grid_plan, run_grid
from extract.ladder import (
    CellRequest,
    create_results_table,
    lookup_variants,
)
from ingest.store import (
    DocumentRecord,
    SnippetRecord,
    commit,
    ensure_schema,
    get_connection,
    insert_document,
    insert_snippet,
)


# ── Fakes ────────────────────────────────────────────────────────────────────
def _resp_found(value, label="Segment EBITDA", src=None):
    payload = {
        "found": True,
        "value": value,
        "printed_label": label,
        "source_string": src if src is not None else value,
    }
    return (200, {"message": {"content": json.dumps(payload)}})


def _resp_not_found():
    payload = {"found": False, "value": None, "printed_label": None,
               "source_string": None}
    return (200, {"message": {"content": json.dumps(payload)}})


def _resp_malformed():
    # non-JSON content -> locate() returns ERROR "json_parse:" -> CellMalfunction
    return (200, {"message": {"content": "THIS IS NOT JSON {["}})


class ScriptedClient:
    """post() inspects the page text in the user message (messages[1].content)
    and returns a canned response for the first matching marker. Records every
    post so tests can assert model-call counts."""

    def __init__(self, script):
        # script: list of (marker:str, kind:str, value:Optional[str])
        self.script = script
        self.posts = []

    def post(self, url, body, timeout_s):
        content = body["messages"][1]["content"]
        self.posts.append(body.get("model"))
        for marker, kind, value in self.script:
            if marker in content:
                if kind == "found":
                    return _resp_found(value)
                if kind == "not_found":
                    return _resp_not_found()
                if kind == "malformed":
                    return _resp_malformed()
        return _resp_not_found()


@dataclasses.dataclass(frozen=True)
class FakeHit:
    snippet_id: int


def make_search(snippet_ids):
    """Return a search_fn matching search(db_path, query, *, k, document=None)
    that ignores its inputs and returns fixed hits, counting its calls."""
    state = {"n": 0}

    def _search(db_path, query, *, k=5, document=None):
        state["n"] += 1
        return [FakeHit(sid) for sid in snippet_ids]

    _search.calls = state
    return _search


# ── Real-schema corpus fixture ───────────────────────────────────────────────
@pytest.fixture
def corpus(tmp_path):
    """A tiny corpus DB built from the real store schema. Three pages:
      A: a table with 'Segment EBITDA' = 907 under 'Q4 FY26'  (verifiable)
      B: unrelated text, no value                             (miss)
      E: unrelated text                                       (malfunction page)
    """
    path = tmp_path / "corpus.db"
    conn = get_connection(str(path))
    ensure_schema(conn)

    doc = DocumentRecord(
        sha256="sha_test_4a",
        path=str(path),
        filename="ER-TEST.pdf",
        company="Hindalco",
        quarter="Q4 FY26",
        doc_type="earnings_release",
        ingested_at="2026-01-01T00:00:00+00:00",
        page_count=3,
    )
    doc_id = insert_document(conn, doc)

    table_json = json.dumps([[["", "Q4 FY26"], ["Segment EBITDA", "907"]]])
    a = SnippetRecord(doc_id=doc_id, page=4,
                      text="MARKER_A Segment EBITDA 907 for Q4 FY26",
                      table_json=table_json)
    b = SnippetRecord(doc_id=doc_id, page=5,
                      text="MARKER_B unrelated narrative with no target value",
                      table_json=None)
    e = SnippetRecord(doc_id=doc_id, page=6,
                      text="MARKER_E a page whose model reply is malformed",
                      table_json=None)
    insert_snippet(conn, a)
    insert_snippet(conn, b)
    insert_snippet(conn, e)
    commit(conn)
    conn.close()

    return path, {"A": a.id, "B": b.id, "E": e.id}


def _row(results_conn, metric="Segment EBITDA", period="Q4 FY26",
         company="Hindalco", segment="Aluminium"):
    return results_conn.execute(
        "SELECT state, value, source_string, filename, page_number FROM results "
        "WHERE company=? AND segment=? AND metric=? AND period=?",
        (company, segment, metric, period),
    ).fetchall()


def _cell(report, metric="Segment EBITDA", period="Q4 FY26"):
    return next(c for c in report.cells
               if c.metric == metric and c.period == period)


# ── Plan / isolation ─────────────────────────────────────────────────────────
def test_build_grid_plan_arity_and_dedupe():
    spec = GridSpec(
        company="Hindalco",
        cells=[("Aluminium", "Segment EBITDA"),
               ("Novelis", "EBITDA"),
               ("Aluminium", "Segment EBITDA")],   # duplicate cell
        periods=["Q1 FY26", "Q4 FY26", "Q1 FY26"],  # duplicate period
    )
    plan = build_grid_plan(spec)
    # 2 unique cells x 2 unique periods
    assert len(plan) == 4
    assert all(isinstance(r, CellRequest) for r in plan)
    assert all(r.company == "Hindalco" for r in plan)
    keys = {(r.segment, r.metric, r.period) for r in plan}
    assert len(keys) == 4
    assert ("Aluminium", "Segment EBITDA", "Q1 FY26") in keys
    assert ("Novelis", "EBITDA", "Q4 FY26") in keys


def test_no_ground_truth_input_structural():
    """Decision 36: nothing on the grid path may take a ground-truth field."""
    forbidden = {"gt", "ground_truth", "expected", "distractors", "answer_key"}
    assert not (set(inspect.signature(build_grid_plan).parameters) & forbidden)
    assert not (set(inspect.signature(run_grid).parameters) & forbidden)
    spec_fields = {f.name for f in dataclasses.fields(GridSpec)}
    assert not (spec_fields & forbidden)


# ── Fresh runs ───────────────────────────────────────────────────────────────
def test_fresh_run_sources_and_persists(corpus, tmp_path):
    corpus_path, ids = corpus
    spec = GridSpec("Hindalco", [("Aluminium", "Segment EBITDA")], ["Q4 FY26"])
    client = ScriptedClient([("MARKER_A", "found", "907")])
    search = make_search([ids["A"]])

    corpus_conn = get_connection(str(corpus_path))
    results_conn = sqlite3.connect(str(tmp_path / "results.db"))
    report = run_grid(
        spec, corpus_db_path=corpus_path, corpus_conn=corpus_conn,
        results_conn=results_conn, client=client,
        gemma_model="gemma-test", qwen_model="qwen-test",
        k=3, force=False, search_fn=search,
    )

    c = _cell(report)
    assert c.origin == "computed"
    assert c.state == "sourced"
    assert c.value == "907"
    assert c.filename == "ER-TEST.pdf"
    assert c.page_number == 4
    assert c.matched_col_header == "Q4 FY26"
    assert c.engine == "gemma"
    assert c.verify_mode == "table"
    assert len(client.posts) >= 1
    assert _row(results_conn) == [("sourced", "907", "907", "ER-TEST.pdf", 4)]

    results_conn.close()
    corpus_conn.close()


def test_fresh_run_flags_on_miss(corpus, tmp_path):
    corpus_path, ids = corpus
    spec = GridSpec("Hindalco", [("Aluminium", "Segment EBITDA")], ["Q4 FY26"])
    client = ScriptedClient([])  # every page -> not_found
    search = make_search([ids["B"]])

    corpus_conn = get_connection(str(corpus_path))
    results_conn = sqlite3.connect(str(tmp_path / "results.db"))
    report = run_grid(
        spec, corpus_db_path=corpus_path, corpus_conn=corpus_conn,
        results_conn=results_conn, client=client,
        gemma_model="gemma-test", qwen_model="qwen-test",
        k=3, force=False, search_fn=search,
    )

    c = _cell(report)
    assert c.origin == "computed"
    assert c.state == "flagged"
    assert c.value is None
    assert c.flag_reason == "not_found"
    assert ids["B"] in tuple(c.page_hints)
    rows = _row(results_conn)
    assert len(rows) == 1
    assert rows[0][0] == "flagged"
    assert rows[0][1] is None

    results_conn.close()
    corpus_conn.close()


# ── Cache / force ────────────────────────────────────────────────────────────
def test_keep_first_second_run_is_free(corpus, tmp_path):
    corpus_path, ids = corpus
    spec = GridSpec("Hindalco", [("Aluminium", "Segment EBITDA")], ["Q4 FY26"])
    client = ScriptedClient([("MARKER_A", "found", "907")])
    corpus_conn = get_connection(str(corpus_path))
    results_conn = sqlite3.connect(str(tmp_path / "results.db"))

    search1 = make_search([ids["A"]])
    run_grid(spec, corpus_db_path=corpus_path, corpus_conn=corpus_conn,
             results_conn=results_conn, client=client,
             gemma_model="gemma-test", qwen_model="qwen-test",
             k=3, force=False, search_fn=search1)

    # Second run: no force, row already present -> served from cache.
    client.posts.clear()
    search2 = make_search([ids["A"]])
    report2 = run_grid(spec, corpus_db_path=corpus_path, corpus_conn=corpus_conn,
                       results_conn=results_conn, client=client,
                       gemma_model="gemma-test", qwen_model="qwen-test",
                       k=3, force=False, search_fn=search2)

    c = _cell(report2)
    assert c.origin == "cache"
    assert c.state == "sourced"
    assert c.value == "907"
    assert len(client.posts) == 0        # zero model calls
    assert search2.calls["n"] == 0       # retrieval skipped too
    assert len(_row(results_conn)) == 1  # still exactly one row

    results_conn.close()
    corpus_conn.close()


def test_force_reextracts_and_replaces(corpus, tmp_path):
    corpus_path, ids = corpus
    spec = GridSpec("Hindalco", [("Aluminium", "Segment EBITDA")], ["Q4 FY26"])
    corpus_conn = get_connection(str(corpus_path))
    results_conn = sqlite3.connect(str(tmp_path / "results.db"))

    # First: sourced 907.
    run_grid(spec, corpus_db_path=corpus_path, corpus_conn=corpus_conn,
             results_conn=results_conn,
             client=ScriptedClient([("MARKER_A", "found", "907")]),
             gemma_model="gemma-test", qwen_model="qwen-test",
             k=3, force=False, search_fn=make_search([ids["A"]]))
    assert _row(results_conn)[0][0] == "sourced"

    # Force with the page now returning NOT_FOUND -> flips to flagged, replaced.
    client2 = ScriptedClient([("MARKER_A", "not_found", None)])
    report = run_grid(spec, corpus_db_path=corpus_path, corpus_conn=corpus_conn,
                      results_conn=results_conn, client=client2,
                      gemma_model="gemma-test", qwen_model="qwen-test",
                      k=3, force=True, search_fn=make_search([ids["A"]]))

    c = _cell(report)
    assert c.origin == "computed"
    assert c.state == "flagged"
    assert len(client2.posts) >= 1
    rows = _row(results_conn)
    assert len(rows) == 1                 # no IntegrityError, replaced in place
    assert rows[0][0] == "flagged"
    assert rows[0][1] is None

    results_conn.close()
    corpus_conn.close()


def test_force_malfunction_preserves_prior_row(corpus, tmp_path):
    corpus_path, ids = corpus
    spec = GridSpec("Hindalco", [("Aluminium", "Segment EBITDA")], ["Q4 FY26"])
    corpus_conn = get_connection(str(corpus_path))
    results_conn = sqlite3.connect(str(tmp_path / "results.db"))

    # First: sourced 907.
    run_grid(spec, corpus_db_path=corpus_path, corpus_conn=corpus_conn,
             results_conn=results_conn,
             client=ScriptedClient([("MARKER_A", "found", "907")]),
             gemma_model="gemma-test", qwen_model="qwen-test",
             k=3, force=False, search_fn=make_search([ids["A"]]))

    # Force re-run that malfunctions -> resolve raises before any delete/persist,
    # so the prior good row must survive untouched.
    client2 = ScriptedClient([("MARKER_A", "malformed", None)])
    report = run_grid(spec, corpus_db_path=corpus_path, corpus_conn=corpus_conn,
                      results_conn=results_conn, client=client2,
                      gemma_model="gemma-test", qwen_model="qwen-test",
                      k=3, force=True, search_fn=make_search([ids["A"]]))

    c = _cell(report)
    assert c.origin == "malfunction"
    assert c.state == "malfunction"
    assert c.value is None
    rows = _row(results_conn)
    assert rows == [("sourced", "907", "907", "ER-TEST.pdf", 4)]

    results_conn.close()
    corpus_conn.close()


def test_malfunction_not_persisted_and_retried(corpus, tmp_path):
    corpus_path, ids = corpus
    spec = GridSpec("Hindalco", [("Aluminium", "Segment EBITDA")], ["Q4 FY26"])
    corpus_conn = get_connection(str(corpus_path))
    results_conn = sqlite3.connect(str(tmp_path / "results.db"))

    client = ScriptedClient([("MARKER_E", "malformed", None)])
    search = make_search([ids["E"]])
    r1 = run_grid(spec, corpus_db_path=corpus_path, corpus_conn=corpus_conn,
                  results_conn=results_conn, client=client,
                  gemma_model="gemma-test", qwen_model="qwen-test",
                  k=3, force=False, search_fn=search)

    assert _cell(r1).origin == "malfunction"
    assert _cell(r1).state == "malfunction"
    # Table exists (created at startup) but no row was written for this cell.
    n = results_conn.execute(
        "SELECT COUNT(*) FROM results WHERE metric=? AND period=?",
        ("Segment EBITDA", "Q4 FY26")).fetchone()[0]
    assert n == 0

    # No cache row -> a plain re-run recomputes (does NOT silently skip).
    client.posts.clear()
    search.calls["n"] = 0
    r2 = run_grid(spec, corpus_db_path=corpus_path, corpus_conn=corpus_conn,
                  results_conn=results_conn, client=client,
                  gemma_model="gemma-test", qwen_model="qwen-test",
                  k=3, force=False, search_fn=search)
    assert _cell(r2).origin == "malfunction"
    assert len(client.posts) >= 1
    assert search.calls["n"] >= 1

    results_conn.close()
    corpus_conn.close()


# ── Seed read-path ───────────────────────────────────────────────────────────
def test_seed_is_loaded_and_used(corpus, tmp_path):
    corpus_path, ids = corpus
    seed_path = tmp_path / "seed.json"
    seed_path.write_text(json.dumps([{
        "company": "Hindalco",
        "segment": "Aluminium",
        "metric": "Segment EBITDA",
        "row_label_variants": ["Segment EBITDA"],
        "col_header_variants": [],
        "source_note": "ER-TEST p4",
    }]), encoding="utf-8")

    spec = GridSpec("Hindalco", [("Aluminium", "Segment EBITDA")], ["Q4 FY26"])
    corpus_conn = get_connection(str(corpus_path))
    results_conn = sqlite3.connect(str(tmp_path / "results.db"))
    report = run_grid(
        spec, corpus_db_path=corpus_path, corpus_conn=corpus_conn,
        results_conn=results_conn,
        client=ScriptedClient([("MARKER_A", "found", "907")]),
        gemma_model="gemma-test", qwen_model="qwen-test",
        k=3, force=False, seed_path=str(seed_path),
        search_fn=make_search([ids["A"]]),
    )

    assert _cell(report).state == "sourced"
    lv = lookup_variants(corpus_conn, "Hindalco", "Aluminium", "Segment EBITDA")
    assert lv is not None
    assert lv.row_label_variants == ("Segment EBITDA",)

    results_conn.close()
    corpus_conn.close()
