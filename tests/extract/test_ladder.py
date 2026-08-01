"""tests/extract/test_ladder.py — acceptance suite for Packet 3C.

FIX-2 (Decisions 41–42): Group F pins the period-always-constrains-the-column
contract — col variants are period_variants(request.period) + seed extras on
every path; seed cols are additive alternates, never a replacement.
"""

import json
import re
import sqlite3
from dataclasses import dataclass, fields

import pytest

from extract.ladder import (
    CellRequest, CellResult, CellMalfunction, LabelVariants, PagePayload,
    create_label_map_table, create_results_table, load_seed, lookup_variants,
    fallback_variants, load_page, resolve_cell, persist_result,
)
from ingest.store import ensure_schema

GEMMA = "gemma4:26b"
QWEN = "qwen3.6:27b"

# ── Fixture DB + snippet insertion ─────────────────────────────────────────────
# The fixture builds the REAL store schema via ingest.store.ensure_schema — it does
# not hand-roll a copy. This binds load_page's production JOIN path (snippets.text /
# snippets.page / snippets.table_json + documents.filename via snippets.doc_id ->
# documents.id) under test, and cannot drift from the store schema. `snippet_id` in
# these tests is snippets.id; each snippet gets its own document row so the store's
# UNIQUE(doc_id, page) never collides across _put calls sharing the default page.
def _db():
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")   # match store.get_connection fidelity
    ensure_schema(conn)                         # real documents + snippets tables
    create_label_map_table(conn)
    create_results_table(conn)
    return conn


def _put(conn, sid, page_text, table_json, filename="ER-May26.pdf", page=4):
    conn.execute(
        "INSERT INTO documents (id, sha256, path, filename, company, quarter,"
        " doc_type, ingested_at, page_count) VALUES (?,?,?,?,?,?,?,?,?)",
        (sid, f"sha-{sid}", f"/docs/{filename}", filename, "Hindalco", "Q1 FY26",
         "earnings_release", "2026-05-01T00:00:00Z", 1),
    )
    conn.execute(
        "INSERT INTO snippets (id, doc_id, page, text, table_json) VALUES (?,?,?,?,?)",
        (sid, sid, page, f"[[PAGE:{sid}]]\n{page_text}", table_json),
    )
    conn.commit()


def _ebitda_table(val):
    return json.dumps([[["Metric", "Q1 FY26"], ["EBITDA/tonne (US$)", val]]])


def _ebitda_page(val):
    return f"EBITDA/tonne (US$) for Q1 FY26 was {val}."


# ── Scripted fake client (the only faked seam — Decision 34) ────────────────────
_MARKER = re.compile(r"\[\[PAGE:([^\]]+)\]\]")


@dataclass
class FakeHit:
    snippet_id: int


class ScriptedClient:
    """Branches on body['model'] and the [[PAGE:x]] marker in the prompt.
    script maps (model, marker) -> one of:
      ("found", value, printed_label, source_string)
      ("notfound",)
      ("http", status_code)
      ("nomessage",)          # 200 but dict lacks 'message'
      ("badjson",)            # 200 but message.content is not JSON
    Unscripted (model, marker) defaults to NOT_FOUND (found=false, all null)."""

    def __init__(self, script):
        self.script = script
        self.calls = []            # list of (model, marker)

    def post(self, url, body, timeout_s):
        model = body["model"]
        content = body["messages"][1]["content"]
        marker = _MARKER.search(content).group(1)
        self.calls.append((model, marker))
        spec = self.script.get((model, marker), ("notfound",))
        kind = spec[0]
        if kind == "http":
            return spec[1], {"error": "boom"}
        if kind == "nomessage":
            return 200, {"unexpected": "shape"}
        if kind == "badjson":
            return 200, {"message": {"content": "not json {{"}}
        if kind == "found":
            _, value, label, src = spec
            payload = {"found": True, "value": value,
                       "printed_label": label, "source_string": src}
        else:  # notfound
            payload = {"found": False, "value": None,
                       "printed_label": None, "source_string": None}
        return 200, {"message": {"content": json.dumps(payload)}}

    def count(self, model, marker):
        return self.calls.count((model, marker))


def _curated(conn, row=("EBITDA/tonne",), col=("Q1 FY26",),
             company="Hindalco", segment="Novelis", metric="EBITDA per tonne"):
    conn.execute(
        "INSERT OR REPLACE INTO label_map VALUES (?,?,?,?,?,?)",
        (company, segment, metric, json.dumps(list(row)), json.dumps(list(col)),
         "test seed"),
    )
    conn.commit()


def _req():
    return CellRequest(company="Hindalco", segment="Novelis",
                       metric="EBITDA per tonne", period="Q1 FY26")


def _run(conn, client, hits):
    return resolve_cell(_req(), hits, conn=conn, client=client,
                        gemma_model=GEMMA, qwen_model=QWEN)


# ══ Group A — results schema (DB-enforced invariants) ═══════════════════════════
def test_state_check_rejects_fourth_state():
    conn = _db()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO results (company,segment,metric,period,state,created_at)"
            " VALUES ('C','S','M','P','maybe','t')")


def test_sourced_requires_source_string():
    conn = _db()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO results (company,segment,metric,period,state,value,"
            "filename,page_number,created_at)"
            " VALUES ('C','S','M','P','sourced','544','f.pdf',4,'t')")  # no source_string


def test_sourced_requires_value():
    conn = _db()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO results (company,segment,metric,period,state,"
            "source_string,filename,page_number,created_at)"
            " VALUES ('C','S','M','P','sourced','544','f.pdf',4,'t')")  # no value


def test_flagged_requires_flag_reason():
    conn = _db()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO results (company,segment,metric,period,state,created_at)"
            " VALUES ('C','S','M','P','flagged','t')")  # no flag_reason


def test_flagged_forbids_value():
    conn = _db()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO results (company,segment,metric,period,state,value,"
            "flag_reason,created_at)"
            " VALUES ('C','S','M','P','flagged','544','ambiguous','t')")  # value present


def test_derived_requires_derivation():
    conn = _db()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO results (company,segment,metric,period,state,value,created_at)"
            " VALUES ('C','S','M','P','derived','12.3','t')")  # no derivation


def test_unique_cell_key_rejects_duplicate():
    conn = _db()
    row = ("INSERT INTO results (company,segment,metric,period,state,flag_reason,"
           "created_at) VALUES ('C','S','M','P','flagged','not_found','t')")
    conn.execute(row)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(row)


def test_valid_sourced_row_inserts():
    conn = _db()
    conn.execute(
        "INSERT INTO results (company,segment,metric,period,state,value,"
        "source_string,filename,page_number,created_at)"
        " VALUES ('C','S','M','P','sourced','544','...544...','f.pdf',4,'t')")
    assert conn.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 1


def test_valid_flagged_row_inserts():
    conn = _db()
    conn.execute(
        "INSERT INTO results (company,segment,metric,period,state,flag_reason,"
        "created_at) VALUES ('C','S','M','P','flagged','not_found','t')")
    assert conn.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 1


# ══ Group B — label_map + seed loader ═══════════════════════════════════════════
def _seed_file(tmp_path):
    p = tmp_path / "seed.json"
    p.write_text(json.dumps([{
        "company": "Hindalco", "segment": "Novelis", "metric": "EBITDA per tonne",
        "row_label_variants": ["EBITDA/tonne", "EBITDA per tonne"],
        "col_header_variants": ["Q1 FY26"],
        "source_note": "printed 'EBITDA/tonne (US$)' on ER-May26 p4 t0",
    }]))
    return str(p)


def test_seed_loader_populates_table(tmp_path):
    conn = _db()
    n = load_seed(conn, _seed_file(tmp_path))
    assert n == 1
    v = lookup_variants(conn, "Hindalco", "Novelis", "EBITDA per tonne")
    assert v == LabelVariants(("EBITDA/tonne", "EBITDA per tonne"), ("Q1 FY26",))


def test_seed_loader_is_idempotent(tmp_path):
    conn = _db()
    path = _seed_file(tmp_path)
    load_seed(conn, path)
    load_seed(conn, path)
    assert conn.execute("SELECT COUNT(*) FROM label_map").fetchone()[0] == 1


def test_lookup_hit_returns_curated_variants():
    conn = _db()
    _curated(conn, row=("EBITDA/tonne",), col=("Q1 FY26",))
    v = lookup_variants(conn, "Hindalco", "Novelis", "EBITDA per tonne")
    assert v == LabelVariants(("EBITDA/tonne",), ("Q1 FY26",))


def test_lookup_miss_returns_none():
    conn = _db()
    assert lookup_variants(conn, "Nobody", "Nowhere", "Nothing") is None


def test_fallback_variants_from_bare_fields():
    v = fallback_variants("EBITDA per tonne", "Q1 FY26")
    assert v == LabelVariants(("EBITDA per tonne",), ("Q1 FY26",))


def test_variants_roundtrip_json():
    conn = _db()
    _curated(conn, row=("A/B (X)", "A per B"), col=())
    v = lookup_variants(conn, "Hindalco", "Novelis", "EBITDA per tonne")
    assert v == LabelVariants(("A/B (X)", "A per B"), ())


# ══ Group C — load_page accessor ════════════════════════════════════════════════
def test_load_page_returns_full_payload():
    conn = _db()
    _put(conn, 7, _ebitda_page("544"), _ebitda_table("544"),
         filename="ER-May26.pdf", page=4)
    p = load_page(conn, 7)
    assert isinstance(p, PagePayload)
    assert "544" in p.page_text and p.filename == "ER-May26.pdf" and p.page_number == 4


def test_load_page_table_json_passthrough():
    conn = _db()
    tj = _ebitda_table("544")
    _put(conn, 8, _ebitda_page("544"), tj)
    assert load_page(conn, 8).table_json == tj


def test_load_page_unknown_snippet_raises():
    conn = _db()
    with pytest.raises(KeyError):
        load_page(conn, 999)


# ══ Group D — ladder logic ══════════════════════════════════════════════════════
def test_gemma_found_and_verified_is_sourced():
    conn = _db(); _curated(conn)
    _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
    client = ScriptedClient({(GEMMA, "1"): ("found", "544", "EBITDA/tonne (US$)", "544")})
    r = _run(conn, client, [FakeHit(1)])
    assert r.state == "sourced" and r.value == "544"
    assert r.engine == "gemma" and r.snippet_id == 1
    assert r.verify_mode in ("table", "narrative")


def test_verify_fail_then_qwen_rescues_same_page():
    conn = _db(); _curated(conn)
    _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
    client = ScriptedClient({
        (GEMMA, "1"): ("found", "999", "EBITDA/tonne (US$)", "999"),  # not on page
        (QWEN, "1"): ("found", "544", "EBITDA/tonne (US$)", "544"),
    })
    r = _run(conn, client, [FakeHit(1)])
    assert r.state == "sourced" and r.value == "544" and r.engine == "qwen"


def test_verify_fail_both_engines_yields_nothing():
    conn = _db(); _curated(conn)
    _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
    client = ScriptedClient({
        (GEMMA, "1"): ("found", "999", "x", "999"),
        (QWEN, "1"): ("found", "888", "x", "888"),
    })
    r = _run(conn, client, [FakeHit(1)])
    assert r.state == "flagged" and r.value is None and r.flag_reason == "not_found"


def test_gemma_notfound_then_qwen_null_escalation_sources():
    conn = _db(); _curated(conn)
    _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
    _put(conn, 2, _ebitda_page("544"), _ebitda_table("544"))
    client = ScriptedClient({
        # Gemma misses both pages (default notfound); Qwen finds on page 2 only.
        (QWEN, "2"): ("found", "544", "EBITDA/tonne (US$)", "544"),
    })
    r = _run(conn, client, [FakeHit(1), FakeHit(2)])
    assert r.state == "sourced" and r.value == "544"
    assert r.engine == "qwen" and r.snippet_id == 2


def test_all_notfound_is_flagged_not_found():
    conn = _db(); _curated(conn)
    _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
    _put(conn, 2, _ebitda_page("544"), _ebitda_table("544"))
    r = _run(conn, ScriptedClient({}), [FakeHit(1), FakeHit(2)])
    assert r.state == "flagged" and r.flag_reason == "not_found"
    assert set(r.page_hints) == {1, 2}


def test_two_pages_agree_sources_best_rank():
    conn = _db(); _curated(conn)
    _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
    _put(conn, 2, _ebitda_page("544"), _ebitda_table("544"))
    client = ScriptedClient({
        (GEMMA, "1"): ("found", "544", "EBITDA/tonne (US$)", "544"),
        (GEMMA, "2"): ("found", "544", "EBITDA/tonne (US$)", "544"),
    })
    r = _run(conn, client, [FakeHit(1), FakeHit(2)])
    assert r.state == "sourced" and r.snippet_id == 1  # best rank wins


def test_two_pages_conflict_is_flagged_ambiguous():
    conn = _db(); _curated(conn)
    _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
    _put(conn, 2, _ebitda_page("462"), _ebitda_table("462"))
    client = ScriptedClient({
        (GEMMA, "1"): ("found", "544", "EBITDA/tonne (US$)", "544"),
        (GEMMA, "2"): ("found", "462", "EBITDA/tonne (US$)", "462"),
    })
    r = _run(conn, client, [FakeHit(1), FakeHit(2)])
    assert r.state == "flagged" and r.value is None
    assert r.flag_reason.startswith("ambiguous")
    assert set(r.page_hints) == {1, 2}


def test_malfunction_raises_and_halts_cell():
    conn = _db(); _curated(conn)
    _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
    client = ScriptedClient({(GEMMA, "1"): ("nomessage",)})  # -> schema_violation:
    with pytest.raises(CellMalfunction) as ei:
        _run(conn, client, [FakeHit(1)])
    assert ei.value.snippet_id == 1 and ei.value.engine == "gemma"
    assert conn.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 0


def test_http_error_is_malfunction():
    conn = _db(); _curated(conn)
    _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
    client = ScriptedClient({(GEMMA, "1"): ("http", 500)})
    with pytest.raises(CellMalfunction):
        _run(conn, client, [FakeHit(1)])


def test_input_too_large_skips_page_then_sources_next():
    conn = _db(); _curated(conn)
    big = "x " * 7000  # > MAX_PAGE_CHARS once combined; locate fails closed
    _put(conn, 1, big, _ebitda_table("544"))
    _put(conn, 2, _ebitda_page("544"), _ebitda_table("544"))
    client = ScriptedClient({(GEMMA, "2"): ("found", "544", "EBITDA/tonne (US$)", "544")})
    r = _run(conn, client, [FakeHit(1), FakeHit(2)])
    assert r.state == "sourced" and r.snippet_id == 2
    assert client.count(GEMMA, "1") == 0  # locate short-circuited; client never called


def test_label_map_variant_is_load_bearing():
    # Same page, same Gemma response. With the curated variant the cell sources;
    # with only the bare-field fallback ("EBITDA per tonne" ⊄ "EBITDA/tonne (US$)")
    # verify fails and the cell flags. This is why Option 2 exists.
    def build(conn):
        _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
        return ScriptedClient({(GEMMA, "1"):
                               ("found", "544", "EBITDA/tonne (US$)", "544")})
    conn_hit = _db(); _curated(conn_hit)          # curated -> "EBITDA/tonne"
    assert _run(conn_hit, build(conn_hit), [FakeHit(1)]).state == "sourced"
    conn_miss = _db()                              # no seed -> fallback only
    assert _run(conn_miss, build(conn_miss), [FakeHit(1)]).state == "flagged"


def test_qwen_called_at_most_once_per_page():
    conn = _db(); _curated(conn)
    _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
    client = ScriptedClient({
        (GEMMA, "1"): ("found", "999", "x", "999"),          # verify-fail
        (QWEN, "1"): ("found", "544", "EBITDA/tonne (US$)", "544"),
    })
    _run(conn, client, [FakeHit(1)])
    assert client.count(QWEN, "1") == 1 and client.count(GEMMA, "1") == 1


def test_verify_fail_page_not_double_escalated():
    # A verify-fail page gets its one Pass-1 Qwen retry and is NOT swept again in
    # Pass 2 (it is not a clean miss). Exactly one Qwen call; cell flags.
    conn = _db(); _curated(conn)
    _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
    client = ScriptedClient({
        (GEMMA, "1"): ("found", "999", "x", "999"),
        (QWEN, "1"): ("found", "777", "x", "777"),   # also off-page -> verify-fail
    })
    r = _run(conn, client, [FakeHit(1)])
    assert r.state == "flagged" and client.count(QWEN, "1") == 1


# ══ Group E — persistence integration + answer-key isolation ════════════════════
def test_persist_sourced_writes_row():
    conn = _db()
    res = CellResult(state="sourced", value="544", snippet_id=1,
                     filename="ER-May26.pdf", page_number=4, source_string="...544...",
                     matched_row_label="EBITDA/tonne (US$)", matched_col_header="Q1 FY26",
                     engine="gemma", verify_mode="table", flag_reason=None, page_hints=())
    persist_result(conn, _req(), res)
    row = conn.execute("SELECT state, value, source_string FROM results").fetchone()
    assert row == ("sourced", "544", "...544...")


def test_persist_flagged_writes_row_with_null_value():
    conn = _db()
    res = CellResult(state="flagged", value=None, snippet_id=None, filename=None,
                     page_number=None, source_string=None, matched_row_label=None,
                     matched_col_header=None, engine=None, verify_mode=None,
                     flag_reason="not_found", page_hints=(1, 2))
    persist_result(conn, _req(), res)
    row = conn.execute("SELECT state, value, flag_reason FROM results").fetchone()
    assert row == ("flagged", None, "not_found")


def test_resolve_cell_takes_no_answer_key_field():
    # Structural guard for Decision 36: the only per-cell inputs are these four,
    # none derivable from ground_truth's expected/distractors.
    names = {f.name for f in fields(CellRequest)}
    assert names == {"company", "segment", "metric", "period"}


# ══ Group F — FIX-2: the period always constrains the column (Decisions 41–42) ══
def _two_period_table():
    return json.dumps([[["Metric", "Q1 FY26", "Q4 FY26"],
                        ["EBITDA/tonne (US$)", "544", "462"]]])


def test_period_constrains_column_even_when_seed_cols_empty():
    # THE FIX-2 break: seed col () used to flow into VerifySpec verbatim, and
    # empty cols mean 'any column passes' — the curated path was WEAKER than
    # fallback. Cols are now period_variants(request.period) + seed extras on
    # every path, so the other-period cell on the same row cannot source.
    conn = _db(); _curated(conn, col=())           # curated entry, empty cols
    _put(conn, 1, "EBITDA/tonne (US$) figures for the year.", _two_period_table())
    client = ScriptedClient({
        (GEMMA, "1"): ("found", "462", "EBITDA/tonne (US$)", "462"),  # Q4 cell
    })
    r = _run(conn, client, [FakeHit(1)])           # request period is Q1 FY26
    assert r.state == "flagged" and r.value is None


def test_period_constrained_correct_column_still_sources():
    conn = _db(); _curated(conn, col=())
    _put(conn, 1, "EBITDA/tonne (US$) figures for the year.", _two_period_table())
    client = ScriptedClient({
        (GEMMA, "1"): ("found", "544", "EBITDA/tonne (US$)", "544"),  # Q1 cell
    })
    r = _run(conn, client, [FakeHit(1)])
    assert r.state == "sourced" and r.value == "544"
    assert r.matched_col_header == "Q1 FY26"


def test_fallback_strips_parenthetical_period():
    # Break 1: 'FY26 (full year)' as a single col variant can never equal a
    # printed header. period_variants strips the parenthetical.
    v = fallback_variants("Consolidated profit after tax", "FY26 (full year)")
    assert v == LabelVariants(("Consolidated profit after tax",), ("FY26",))


def test_full_year_request_rejects_quarter_column_value():
    # Break 2 end-to-end: under token-subset, 'FY26' ⊆ 'Q4 FY26' let a
    # full-year question source the Q4 cell. Equality refuses the Q4 claim;
    # the Qwen retry's FY-cell claim verifies under the period-derived 'FY26'.
    conn = _db(); _curated(conn, col=())
    tj = json.dumps([[["Metric", "Q4 FY26", "FY26"],
                      ["EBITDA/tonne (US$)", "462", "1,855"]]])
    _put(conn, 1, "annual summary", tj)
    client = ScriptedClient({
        (GEMMA, "1"): ("found", "462", "EBITDA/tonne (US$)", "462"),
        (QWEN, "1"): ("found", "1,855", "EBITDA/tonne (US$)", "1,855"),
    })
    req = CellRequest(company="Hindalco", segment="Novelis",
                      metric="EBITDA per tonne", period="FY26 (full year)")
    r = resolve_cell(req, [FakeHit(1)], conn=conn, client=client,
                     gemma_model=GEMMA, qwen_model=QWEN)
    assert r.state == "sourced" and r.value == "1,855" and r.engine == "qwen"
    assert r.matched_col_header == "FY26"


def test_seed_col_variants_are_additive_alternates():
    # Seed cols no longer replace the period-derived variant; they extend it.
    # A document phrasing the period as 'Quarter ended June 2025' passes via
    # the user-verified seed alternate while the period constraint stays live.
    # (Authoring rule: seed cols only for metrics where the alternate cannot
    # collide across that metric's question periods — seed entries are
    # period-blind.)
    conn = _db(); _curated(conn, col=("Quarter ended June 2025",))
    tj = json.dumps([[["Metric", "Quarter ended June 2025"],
                      ["EBITDA/tonne (US$)", "544"]]])
    _put(conn, 1, "quarterly summary", tj)
    client = ScriptedClient({
        (GEMMA, "1"): ("found", "544", "EBITDA/tonne (US$)", "544"),
    })
    r = _run(conn, client, [FakeHit(1)])
    assert r.state == "sourced" and r.matched_col_header == "Quarter ended June 2025"


# ══ Group G — Packet 3D-FIX additions ══════════════════════════════════════════
def test_ladder_1a_page_sources_through_verify():
    conn = _db(); _curated(conn)
    _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
    # Scripted payload returning 1a shape: value is null/blank, source_string is clean numeric "544"
    scripted_json = json.dumps({"found": True, "value": None, "printed_label": "EBITDA/tonne (US$)", "source_string": "544"})
    client = ScriptedClient({(GEMMA, "1"): ("badjson",)})  # standard ScriptedClient doesn't format 1a natively, so override via post intercept or payload
    # Override client.post to return 1a payload
    def custom_post(url, body, timeout_s):
        return 200, {"message": {"content": scripted_json}}
    client.post = custom_post
    r = _run(conn, client, [FakeHit(1)])
    assert r.state == "sourced" and r.value == "544"
    assert r.manual_refs == ()


def test_ladder_1b_page_contributes_manual_ref():
    conn = _db(); _curated(conn)
    prose = "declined to 19.20 tCO2e per tonne"
    _put(conn, 1, prose, _ebitda_table("544"))
    scripted_json = json.dumps({"found": True, "value": None, "printed_label": "GHG intensity", "source_string": prose})
    client = ScriptedClient({})
    def custom_post(url, body, timeout_s):
        return 200, {"message": {"content": scripted_json}}
    client.post = custom_post
    r = _run(conn, client, [FakeHit(1)])
    assert r.state == "flagged" and r.flag_reason == "not_found"
    assert prose in r.manual_refs


def test_ladder_malfunction_carries_raw():
    conn = _db(); _curated(conn)
    _put(conn, 1, _ebitda_page("544"), _ebitda_table("544"))
    client = ScriptedClient({(GEMMA, "1"): ("badjson",)})
    with pytest.raises(CellMalfunction) as ei:
        _run(conn, client, [FakeHit(1)])
    assert ei.value.raw_response == "not json {{"


def test_ladder_persist_manual_refs_round_trip():
    conn = _db()
    res = CellResult(
        state="flagged",
        value=None,
        snippet_id=None,
        filename=None,
        page_number=None,
        source_string=None,
        matched_row_label=None,
        matched_col_header=None,
        engine=None,
        verify_mode=None,
        flag_reason="not_found",
        page_hints=(1, 2),
        manual_refs=("some located prose context",),
    )
    persist_result(conn, _req(), res)
    row = conn.execute("SELECT manual_refs FROM results").fetchone()
    assert json.loads(row[0]) == ["some located prose context"]
