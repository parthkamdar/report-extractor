# PACKET-3C — extract/ladder.py + results persistence

*Phase 3, Packet 3C. Author: architect. Implementer: Antigravity agent.*
*One module + one persistence layer. Implement `extract/ladder.py` to pass the acceptance suite in §7 verbatim. Do not modify tests, ground truth, `verify.py`, `extract.py`, or anything under `ingest/` or `retrieval/`.*

---

## 1. Objective

Deliver the escalation **ladder** that sits on top of `locate()` (3B) and the **verify gate** (3A), plus the **results** and **label_map** persistence. The ladder is the deterministic decision layer the project thesis promises: the model locates, this code decides whether to trust it. Everything here is plain Python + SQLite, tested against a scripted fake client. No live model call runs in the gate (Decision 34). No live-model measurement happens here — that is 3D's job.

The ladder owns the three things Decision 33 pushed out of the model: page selection/ordering, multi-page conflict resolution, and engine escalation.

## 2. The four contract items — settled

1. **Page policy — verify-all-then-resolve.** Run the ladder across the top-k hits in rank order and collect every value that verifies. If all verified values agree under `values_equivalent`, source the best-ranked one. If two or more disagree under the same spec, the cell is **flagged (ambiguous)** — never picked. Stopping at the first verifying page is forbidden: verify confirms label + period but **not segment**, so first-verify-wins can silently source the wrong segment on same-label-cross-segment pages ($544/$462 on ER-May26 p4 t0, $1,756 on t1, all printed 'EBITDA/tonne'). Flag-don't-fabricate, made into a rule.

2. **`table_json` access — re-read from SQLite by `snippet_id`.** Retrieval stays sealed (40 tests untouched). The ladder depends on `SearchHit` for `snippet_id` and list order (= rank) only; it ignores `has_table`. `load_page(conn, snippet_id)` reconstructs the full page payload (`page_text`, `filename`, `page_number`, `table_json`) directly from the store. `locate()` needs the whole page, so page text is read from the store, never from a hit's text field.

3. **`VerifySpec` variants — from the label map, with a bare-field fallback; never from `expected` (Decision 36).** A thin slice of the Phase-4 label map lands here: a `label_map` table keyed `(company, segment, metric)` holding curated row/column variant lists, plus a lookup that returns a `VerifySpec` skeleton. On a miss, variants fall back to the bare question fields (`metric` → row, `period` → col). The curated seed is **authored by the architect from the printed PDFs**, hash-pinned like the sacred test files, and agents may not edit it. No field derived from `ground_truth.json`'s `expected`/`distractors` may ever reach a variant. This is the load-bearing defence against cross-company vocabulary variability, and it is the one spot where a shortcut through the answer key would make 3D pass while proving nothing.

4. **Escalation triggers, keyed to 3B's error prefixes:**
   - `FOUND` + verify **pass** → verified candidate.
   - `FOUND` + verify **fail** → **one** Qwen retry on the *same page*; if still unverified, the page yields nothing (log `fail_reason`); the unverified value is never sourced.
   - `NOT_FOUND` → clean miss; eligible for the Qwen null-escalation sweep (§4 Pass 2).
   - `ERROR` with prefix `input_too_large:` → page unusable, deterministic — **skip** to the next page (not a malfunction).
   - `ERROR` with any other prefix (`transport:` `http_status:` `empty_content:` `json_parse:` `schema_violation:` `inconsistent:`) → **malfunction**: raise `CellMalfunction` and halt the cell. Malfunctions are statements about the plumbing, not the data; writing one as "not found — manual check" is the "broken model looks healthy" failure Decision 33 warns against, one layer up. They never enter the results table.

**Engine escalation is per-cell.** Gemma sweeps all k pages first; Qwen is used (a) once per verify-fail page, and (b) as a second sweep over the clean-miss pages only if the whole cell came up empty. A page is never Qwen-called twice. Worst-case Qwen calls per cell are bounded by k; 3D measures the real count.

## 3. File layout

```
extract/
  ladder.py        # NEW — this packet
tests/extract/
  test_ladder.py   # NEW — the acceptance suite in §7 (architect-owned, sacred)
workpackets/phase 3/
  PACKET-3C.md     # this file
```

`ladder.py` imports from `extract.extract` (`LocateRequest`, `locate`, `LocateResult`, `ModelClient`) and `extract.verify` (`VerifySpec`, `verify_snippet`, `values_equivalent`). It adds no new dependency beyond the stdlib (`sqlite3`, `json`, `dataclasses`, `datetime`, `typing`).

## 4. The ladder algorithm (normative)

`resolve_cell` is **pure with respect to the results table** — it reads `snippets` and `label_map`, returns a `CellResult`, and writes nothing. Persistence is a separate call. This keeps resolution testable without side effects and lets 3D own transaction boundaries.

```
variants = lookup_variants(conn, company, segment, metric)
           or fallback_variants(metric, period)

verified      = []   # _Verified entries, one per page that yielded a trusted value
clean_misses  = []   # (rank, hit, page) where Gemma returned NOT_FOUND

# ── Pass 1: Gemma sweep, with one Qwen retry per verify-fail page ──
for rank, hit in enumerate(hits):
    page = load_page(conn, hit.snippet_id)
    res  = locate(<page>, client, model=gemma_model)
    kind = classify(res)                      # FOUND | NOT_FOUND | SKIP | MALFUNCTION
    if kind == MALFUNCTION: raise CellMalfunction(res.error, <provenance>, engine="gemma")
    if kind == SKIP:        continue          # input_too_large — page unusable
    if kind == NOT_FOUND:   clean_misses.append((rank, hit, page)); continue

    vres = verify_snippet(spec(res.value, variants), page.page_text, page.table_json)
    if vres.passed:
        verified.append(_Verified(res.value, page, rank, "gemma", vres)); continue

    # verify-fail → exactly one Qwen retry on THIS page
    qres = locate(<same page>, client, model=qwen_model)
    qk   = classify(qres)
    if qk == MALFUNCTION: raise CellMalfunction(qres.error, <provenance>, engine="qwen")
    if qk == FOUND:
        qv = verify_snippet(spec(qres.value, variants), page.page_text, page.table_json)
        if qv.passed:
            verified.append(_Verified(qres.value, page, rank, "qwen", qv)); continue
    # still unverified → page yields nothing. NOT added to clean_misses (it was a
    # verify-fail, already escalated; it must not get a second Qwen sweep in Pass 2).

# ── Pass 2: Qwen null-escalation — only if nothing verified AND clean misses exist ──
if not verified and clean_misses:
    for rank, hit, page in clean_misses:
        qres = locate(<page>, client, model=qwen_model)
        qk   = classify(qres)
        if qk == MALFUNCTION: raise CellMalfunction(qres.error, <provenance>, engine="qwen")
        if qk == FOUND:
            qv = verify_snippet(spec(qres.value, variants), page.page_text, page.table_json)
            if qv.passed:
                verified.append(_Verified(qres.value, page, rank, "qwen", qv))

# ── Resolution ──
if not verified:
    return CellResult(state="flagged", value=None, flag_reason="not_found",
                      page_hints=<all hit snippet_ids>)
best = min(verified, key=rank)
if all(values_equivalent(best.value, v.value) for v in verified):
    return CellResult(state="sourced", value=best.value, <provenance from best>)
return CellResult(state="flagged", value=None,
                  flag_reason="ambiguous: conflicting verified values",
                  page_hints=<snippet_ids of verified entries>)
```

Notes that the tests pin:
- `spec(value, variants)` = `VerifySpec(value=value, row_label_variants=variants.row_label_variants, col_header_variants=variants.col_header_variants)`.
- Agreement is checked pairwise against the **best-ranked** verified value (defensive against `values_equivalent`'s non-transitive scale-word branch).
- A verify-fail page is never in `clean_misses`, so it never gets a Pass-2 Qwen call. A clean-miss page never got a Pass-1 verify-fail retry. Hence: **at most one Qwen call per page**.
- A flagged cell carries **no value** — enforced again by the DB CHECK in §6.

## 5. Interface contract (`extract/ladder.py`)

```python
"""extract/ladder.py — escalation ladder + results persistence (Packet 3C)"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, Optional, Protocol, Sequence

from extract.extract import LocateRequest, LocateResult, ModelClient, locate
from extract.verify import VerifySpec, verify_snippet, values_equivalent


# ── Inputs ───────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class CellRequest:
    company: str
    segment: str
    metric: str
    period: str
    # NOTE (Decision 36): these four are the ONLY per-cell inputs. There is no
    # channel here for any field derived from ground_truth's expected/distractors.


class Hit(Protocol):
    """Minimal view of a retrieval SearchHit: the ladder needs only the id.
    List order is treated as rank order. `has_table` is deliberately ignored."""
    snippet_id: int


@dataclass(frozen=True)
class PagePayload:
    page_text: str
    filename: str
    page_number: int
    table_json: Optional[str]


@dataclass(frozen=True)
class LabelVariants:
    row_label_variants: tuple[str, ...]
    col_header_variants: tuple[str, ...]


# ── Outputs ──────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class CellResult:
    state: Literal["sourced", "flagged"]      # the ladder never emits "derived"
    value: Optional[str]                       # None iff flagged
    snippet_id: Optional[int]
    filename: Optional[str]
    page_number: Optional[int]
    source_string: Optional[str]
    matched_row_label: Optional[str]
    matched_col_header: Optional[str]
    engine: Optional[str]                      # "gemma" | "qwen" (sourced only)
    verify_mode: Optional[str]                 # "table" | "narrative" (sourced only)
    flag_reason: Optional[str]                 # non-None iff flagged
    page_hints: tuple[int, ...]                # snippet_ids for manual-check hints


class CellMalfunction(Exception):
    """Raised when locate() returns a non-input_too_large ERROR. Halts the cell.
    Carries provenance so 3D's harness can log it and decide whether to abort."""
    def __init__(self, error: str, *, snippet_id: int, filename: str,
                 page_number: int, engine: str):
        super().__init__(error)
        self.error = error
        self.snippet_id = snippet_id
        self.filename = filename
        self.page_number = page_number
        self.engine = engine


# ── SQLite accessors ─────────────────────────────────────────────────────────
def load_page(conn: sqlite3.Connection, snippet_id: int) -> PagePayload: ...
    # Read-only. Reconstruct the full page payload from the snippets table by id.
    # Raises KeyError if the snippet_id is absent (a missing page mid-run is a bug,
    # not a miss). Prefer reusing an existing store.py accessor if one returns these
    # four fields by snippet_id; otherwise add a thin read-only SELECT. Must not
    # write to or alter any retrieval/ingest table.

def create_label_map_table(conn: sqlite3.Connection) -> None: ...
def create_results_table(conn: sqlite3.Connection) -> None: ...

def load_seed(conn: sqlite3.Connection, path: str) -> int: ...
    # Read a document-sourced seed file (schema in §6) into label_map via
    # INSERT OR REPLACE keyed (company, segment, metric). Idempotent per key.
    # Returns the number of rows written. The seed's provenance is the printed
    # documents — NEVER ground_truth.json.

def lookup_variants(conn: sqlite3.Connection, company: str, segment: str,
                    metric: str) -> Optional[LabelVariants]: ...
    # Curated variants for the key, or None on a miss.

def fallback_variants(metric: str, period: str) -> LabelVariants:
    return LabelVariants((metric,), (period,))


# ── Ladder + persistence ─────────────────────────────────────────────────────
def resolve_cell(request: CellRequest, hits: Sequence[Hit], *,
                 conn: sqlite3.Connection, client: ModelClient,
                 gemma_model: str, qwen_model: str) -> CellResult: ...
    # The algorithm in §4. Pure w.r.t. the results table. May raise CellMalfunction.

def persist_result(conn: sqlite3.Connection, request: CellRequest,
                   result: CellResult) -> None: ...
    # INSERT one row into results. `derivation` is always None here (the ladder
    # never derives). page_hints -> JSON string. created_at -> UTC ISO-8601.
    # Relies on the DB CHECK constraints as a second line of defence.
```

## 6. Schemas

### 6.1 `label_map`

```sql
CREATE TABLE IF NOT EXISTS label_map (
    company              TEXT NOT NULL,
    segment              TEXT NOT NULL,
    metric               TEXT NOT NULL,
    row_label_variants   TEXT NOT NULL,   -- JSON array of strings
    col_header_variants  TEXT NOT NULL,   -- JSON array of strings (may be [])
    source_note          TEXT,            -- printed-doc provenance, e.g. "ER-May26 p4 t0"
    PRIMARY KEY (company, segment, metric)
);
```

Seed file format (JSON array; the real corpus seed is architect-authored and hash-pinned):

```json
[
  {
    "company": "Hindalco",
    "segment": "Novelis",
    "metric": "EBITDA per tonne",
    "row_label_variants": ["EBITDA/tonne", "EBITDA per tonne"],
    "col_header_variants": ["Q1 FY26"],
    "source_note": "printed 'EBITDA/tonne (US$)' on ER-May26 p4 t0"
  }
]
```

### 6.2 `results` — no fourth state, enforced by the database

```sql
CREATE TABLE IF NOT EXISTS results (
    id                 INTEGER PRIMARY KEY,
    company            TEXT NOT NULL,
    segment            TEXT NOT NULL,
    metric             TEXT NOT NULL,
    period             TEXT NOT NULL,
    state              TEXT NOT NULL,
    value              TEXT,
    snippet_id         INTEGER,
    filename           TEXT,
    page_number        INTEGER,
    source_string      TEXT,
    matched_row_label  TEXT,
    matched_col_header TEXT,
    engine             TEXT,
    verify_mode        TEXT,
    flag_reason        TEXT,
    page_hints         TEXT,
    derivation         TEXT,
    created_at         TEXT NOT NULL,
    UNIQUE (company, segment, metric, period),
    CHECK (state IN ('sourced', 'derived', 'flagged')),
    CHECK (
        (state = 'sourced' AND value IS NOT NULL AND source_string IS NOT NULL
                           AND filename IS NOT NULL AND page_number IS NOT NULL)
     OR (state = 'derived' AND value IS NOT NULL AND derivation IS NOT NULL)
     OR (state = 'flagged' AND value IS NULL AND flag_reason IS NOT NULL)
    )
);
```

The second CHECK is the principle made structural: a sourced cell can never lack provenance, a flagged cell can never carry a value, and `derived` (Phase 4's state) is reserved but unreachable from this packet. The ladder emits only `sourced`/`flagged`; the schema still admits `derived` so Phase 4 needs no migration.

> ⚠ **ARCHITECT TO CONFIRM BEFORE HANDOFF (not the agent's job):** the `snippets` column names used by `load_page` and by the test fixture DDL in §7 (`snippet_id`, `filename`, `page_number`, `page_text`, `table_json`) must be reconciled against `ingest/store.py`. This is the single field-mapping bind I flagged. If the real names differ, I adjust `load_page`'s query and the fixture DDL together; the *assertions* do not change.

## 7. Acceptance suite — `tests/extract/test_ladder.py`

Architect-owned and sacred. The agent implements `ladder.py` to make these pass and does not touch this file. All model behaviour is scripted through a fake client; `verify.py` and `locate()` run for real. Test count is whatever pytest collects from the functions below (Decision 35: the user runs the full suite from a clean terminal after the agent's session closes; that run is the evidence).

```python
"""tests/extract/test_ladder.py — acceptance suite for Packet 3C."""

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

GEMMA = "gemma4:26b"
QWEN = "qwen3.6:27b"

# ── Fixture DB + snippet insertion ─────────────────────────────────────────────
# ⚠ snippets DDL mirrors ingest/store.py; column names are the flagged bind (§6).
_SNIPPETS_DDL = """
CREATE TABLE snippets (
    snippet_id  INTEGER PRIMARY KEY,
    filename    TEXT NOT NULL,
    page_number INTEGER NOT NULL,
    page_text   TEXT NOT NULL,
    table_json  TEXT
);
"""


def _db():
    conn = sqlite3.connect(":memory:")
    conn.execute(_SNIPPETS_DDL)
    create_label_map_table(conn)
    create_results_table(conn)
    return conn


def _put(conn, sid, page_text, table_json, filename="ER-May26.pdf", page=4):
    conn.execute(
        "INSERT INTO snippets (snippet_id, filename, page_number, page_text, table_json)"
        " VALUES (?,?,?,?,?)",
        (sid, filename, page, f"[[PAGE:{sid}]]\n{page_text}", table_json),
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
```

## 8. Constraints (the principles, restated for the implementer)

- The LLM locates; this code decides trust. No value reaches `sourced` without a `verify_snippet` pass on the same page it was located on.
- Flag, don't fabricate. Exactly three result states, DB-enforced. A flagged cell carries no value.
- All arithmetic in Python — but there is none here; the ladder selects and verifies, it never computes. `derived` is Phase 4's.
- Local & free; plain debuggable Python; no agent frameworks; no new dependencies.
- No live model call in the gate. The only faked seam is the `ModelClient` (Decision 34).
- Do not touch `verify.py`, `extract.py`, `retrieval/`, `ingest/`, ground truth, or this test file.

## 9. Delivery & evidence (Decision 35)

The agent's report pastes: the scoped `pytest tests/extract/test_ladder.py` run, `git status --porcelain`, the sacred-file hashes (unchanged), and attaches `git diff` as a file. The full-suite run is produced by the user from a clean terminal after the agent's session closes; no packet is accepted without it. A green gate is evidence the module is deterministic, not that it is correct — both defects last session were found by line-reading the diff, not by the gate.

---

*New decisions this session (to be appended to DECISIONS.md at 3C closeout, not now): page policy = verify-all-then-resolve; malfunctions raise `CellMalfunction` and stay out of results; the Phase-4 label map's read path lands early in 3C keyed (company, segment, metric) with a document-sourced, hash-pinned seed; engine escalation is per-cell with ≤1 Qwen call per page; `table_json` and full page payload are re-read from SQLite by `snippet_id`, leaving retrieval sealed.*
