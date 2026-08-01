"""extract/ladder.py — escalation ladder + results persistence (Packet 3C)"""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
import sqlite3
from typing import Literal, Optional, Protocol, Sequence

from extract.extract import LocateRequest, LocateResult, ModelClient, locate
from extract.verify import VerifySpec, verify_snippet, values_equivalent, VerifyResult


# ── Inputs ───────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class CellRequest:
    company: str
    segment: str
    metric: str
    period: str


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
    manual_refs: tuple[str, ...] = ()          # human hints from 1b NOT_FOUND contexts


class CellMalfunction(Exception):
    """Raised when locate() returns a non-input_too_large ERROR. Halts the cell.
    Carries provenance so 3D's harness can log it and decide whether to abort."""
    def __init__(self, error: str, *, snippet_id: int, filename: str,
                 page_number: int, engine: str, raw_response: str = ""):
        super().__init__(error)
        self.error = error
        self.snippet_id = snippet_id
        self.filename = filename
        self.page_number = page_number
        self.engine = engine
        self.raw_response = raw_response


# ── SQLite accessors ─────────────────────────────────────────────────────────
def load_page(conn: sqlite3.Connection, snippet_id: int) -> PagePayload:
    """Read-only. Reconstruct the full page payload from the store by snippet id
    (snippets.id). Joins documents for the filename. Raises KeyError if absent."""
    cursor = conn.cursor()
    cursor.execute(
        "SELECT s.text, d.filename, s.page, s.table_json "
        "FROM snippets s JOIN documents d ON s.doc_id = d.id "
        "WHERE s.id = ?",
        (snippet_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise KeyError(f"Snippet ID {snippet_id} not found in store.")
    return PagePayload(
        page_text=row[0], filename=row[1], page_number=row[2], table_json=row[3],
    )


def create_label_map_table(conn: sqlite3.Connection) -> None:
    ddl = """
    CREATE TABLE IF NOT EXISTS label_map (
        company              TEXT NOT NULL,
        segment              TEXT NOT NULL,
        metric               TEXT NOT NULL,
        row_label_variants   TEXT NOT NULL,   -- JSON array of strings
        col_header_variants  TEXT NOT NULL,   -- JSON array of strings (may be [])
        source_note          TEXT,            -- printed-doc provenance, e.g. "ER-May26 p4 t0"
        PRIMARY KEY (company, segment, metric)
    );
    """
    conn.execute(ddl)
    conn.commit()


def create_results_table(conn: sqlite3.Connection) -> None:
    ddl = """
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
        manual_refs        TEXT,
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
    """
    conn.execute(ddl)
    conn.commit()


def load_seed(conn: sqlite3.Connection, path: str) -> int:
    create_label_map_table(conn)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    count = 0
    for item in data:
        company = item["company"]
        segment = item["segment"]
        metric = item["metric"]
        row_vars = json.dumps(item["row_label_variants"])
        col_vars = json.dumps(item["col_header_variants"])
        source_note = item.get("source_note")
        conn.execute(
            """
            INSERT OR REPLACE INTO label_map
            (company, segment, metric, row_label_variants, col_header_variants, source_note)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (company, segment, metric, row_vars, col_vars, source_note)
        )
        count += 1
    conn.commit()
    return count


def lookup_variants(conn: sqlite3.Connection, company: str, segment: str,
                    metric: str) -> Optional[LabelVariants]:
    cursor = conn.cursor()
    cursor.execute(
        "SELECT row_label_variants, col_header_variants FROM label_map WHERE company = ? AND segment = ? AND metric = ?",
        (company, segment, metric)
    )
    row = cursor.fetchone()
    if row is None:
        return None
    row_vars = tuple(json.loads(row[0]))
    col_vars = tuple(json.loads(row[1]))
    return LabelVariants(row_label_variants=row_vars, col_header_variants=col_vars)


_PAREN = re.compile(r"\([^)]*\)")

def period_variants(period: str) -> tuple[str, ...]:
    """Column variants derived from a question period (Decision 42).

    Strips parenthetical qualifiers: 'FY26 (full year)' -> ('FY26',).
    Periods without parentheticals pass through: 'Q1 FY26' -> ('Q1 FY26',).
    """
    base = " ".join(_PAREN.sub(" ", period).split())
    return (base,) if base else (period,)


def fallback_variants(metric: str, period: str) -> LabelVariants:
    return LabelVariants((metric,), period_variants(period))


@dataclass
class _Verified:
    value: str
    snippet_id: int
    page: PagePayload
    rank: int
    engine: str
    vres: VerifyResult


# ── Ladder + persistence ─────────────────────────────────────────────────────
def resolve_cell(request: CellRequest, hits: Sequence[Hit], *,
                 conn: sqlite3.Connection, client: ModelClient,
                 gemma_model: str, qwen_model: str) -> CellResult:
    variants = lookup_variants(conn, request.company, request.segment, request.metric)
    if variants is None:
        variants = fallback_variants(request.metric, request.period)

    base_cols = period_variants(request.period)
    extra_cols = tuple(c for c in variants.col_header_variants if c not in base_cols)
    col_vars = base_cols + extra_cols

    def spec_for(val: str) -> VerifySpec:
        return VerifySpec(
            value=val,
            row_label_variants=variants.row_label_variants,
            col_header_variants=col_vars,
        )

    verified: list[_Verified] = []
    clean_misses: list[tuple[int, Hit, PagePayload]] = []
    manual_refs: list[str] = []

    # ── Pass 1: Gemma sweep, with one Qwen retry per verify-fail page ──
    for rank, hit in enumerate(hits):
        page = load_page(conn, hit.snippet_id)
        loc_req = LocateRequest(
            metric=request.metric,
            segment=request.segment,
            period=request.period,
            page_text=page.page_text,
            snippet_id=hit.snippet_id,
            filename=page.filename,
            page_number=page.page_number,
        )
        res = locate(loc_req, client=client, model=gemma_model)
        if res.outcome == "ERROR":
            if res.error and res.error.startswith("input_too_large:"):
                continue
            else:
                raise CellMalfunction(
                    res.error or "unknown error",
                    snippet_id=hit.snippet_id,
                    filename=page.filename,
                    page_number=page.page_number,
                    engine="gemma",
                    raw_response=res.raw_response,
                )
        elif res.outcome == "NOT_FOUND":
            clean_misses.append((rank, hit, page))
            if res.located_context and res.located_context not in manual_refs:
                manual_refs.append(res.located_context)
            continue
        elif res.outcome == "FOUND":
            assert res.value is not None
            vres = verify_snippet(spec_for(res.value), page.page_text, page.table_json)
            if vres.passed:
                verified.append(_Verified(res.value, hit.snippet_id, page, rank, "gemma", vres))
                continue

            # verify-fail → exactly one Qwen retry on THIS page
            qres = locate(loc_req, client=client, model=qwen_model)
            if qres.outcome == "ERROR":
                if qres.error and qres.error.startswith("input_too_large:"):
                    continue
                else:
                    raise CellMalfunction(
                        qres.error or "unknown error",
                        snippet_id=hit.snippet_id,
                        filename=page.filename,
                        page_number=page.page_number,
                        engine="qwen",
                        raw_response=qres.raw_response,
                    )
            elif qres.outcome == "NOT_FOUND":
                if qres.located_context and qres.located_context not in manual_refs:
                    manual_refs.append(qres.located_context)
            elif qres.outcome == "FOUND":
                assert qres.value is not None
                qv = verify_snippet(spec_for(qres.value), page.page_text, page.table_json)
                if qv.passed:
                    verified.append(_Verified(qres.value, hit.snippet_id, page, rank, "qwen", qv))
                    continue
            # still unverified → page yields nothing. NOT added to clean_misses.

    # ── Pass 2: Qwen null-escalation — only if nothing verified AND clean misses exist ──
    if not verified and clean_misses:
        for rank, hit, page in clean_misses:
            loc_req = LocateRequest(
                metric=request.metric,
                segment=request.segment,
                period=request.period,
                page_text=page.page_text,
                snippet_id=hit.snippet_id,
                filename=page.filename,
                page_number=page.page_number,
            )
            qres = locate(loc_req, client=client, model=qwen_model)
            if qres.outcome == "ERROR":
                if qres.error and qres.error.startswith("input_too_large:"):
                    continue
                else:
                    raise CellMalfunction(
                        qres.error or "unknown error",
                        snippet_id=hit.snippet_id,
                        filename=page.filename,
                        page_number=page.page_number,
                        engine="qwen",
                        raw_response=qres.raw_response,
                    )
            elif qres.outcome == "NOT_FOUND":
                if qres.located_context and qres.located_context not in manual_refs:
                    manual_refs.append(qres.located_context)
            elif qres.outcome == "FOUND":
                assert qres.value is not None
                qv = verify_snippet(spec_for(qres.value), page.page_text, page.table_json)
                if qv.passed:
                    verified.append(_Verified(qres.value, hit.snippet_id, page, rank, "qwen", qv))

    # ── Resolution ──
    if not verified:
        return CellResult(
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
            page_hints=tuple(h.snippet_id for h in hits),
            manual_refs=tuple(manual_refs),
        )

    best = min(verified, key=lambda v: v.rank)

    if all(values_equivalent(best.value, v.value) for v in verified):
        return CellResult(
            state="sourced",
            value=best.value,
            snippet_id=best.snippet_id,
            filename=best.page.filename,
            page_number=best.page.page_number,
            source_string=best.vres.source_string,
            matched_row_label=best.vres.matched_row_label,
            matched_col_header=best.vres.matched_col_header,
            engine=best.engine,
            verify_mode=best.vres.mode,
            flag_reason=None,
            page_hints=tuple(v.snippet_id for v in verified),
            manual_refs=(),
        )

    return CellResult(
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
        flag_reason="ambiguous: conflicting verified values",
        page_hints=tuple(v.snippet_id for v in verified),
        manual_refs=tuple(manual_refs),
    )


def persist_result(conn: sqlite3.Connection, request: CellRequest,
                   result: CellResult) -> None:
    create_results_table(conn)
    created_at = datetime.now(timezone.utc).isoformat()
    page_hints_json = json.dumps(list(result.page_hints))
    manual_refs_json = json.dumps(list(result.manual_refs))
    conn.execute(
        """
        INSERT INTO results (
            company, segment, metric, period, state, value,
            snippet_id, filename, page_number, source_string,
            matched_row_label, matched_col_header, engine, verify_mode,
            flag_reason, page_hints, manual_refs, derivation, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            request.company,
            request.segment,
            request.metric,
            request.period,
            result.state,
            result.value,
            result.snippet_id,
            result.filename,
            result.page_number,
            result.source_string,
            result.matched_row_label,
            result.matched_col_header,
            result.engine,
            result.verify_mode,
            result.flag_reason,
            page_hints_json,
            manual_refs_json,
            None,
            created_at,
        ),
    )
    conn.commit()

