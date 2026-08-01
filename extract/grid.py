"""extract/grid.py — grid driver + caching / upsert (Packet 4A)"""

from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
from typing import Callable, Literal, Optional, Sequence

from extract.extract import ModelClient
from extract.ladder import (
    CellRequest,
    CellResult,
    CellMalfunction,
    Hit,
    create_label_map_table,
    create_results_table,
    load_seed,
    persist_result,
    resolve_cell,
)


@dataclass(frozen=True)
class GridSpec:
    company: str
    cells: Sequence[tuple[str, str]]   # (segment, metric) pairs
    periods: Sequence[str]


def build_grid_plan(spec: GridSpec) -> list[CellRequest]:
    seen: set[tuple[str, str, str]] = set()
    plan: list[CellRequest] = []
    for segment, metric in spec.cells:
        for period in spec.periods:
            key = (segment, metric, period)
            if key not in seen:
                seen.add(key)
                plan.append(
                    CellRequest(
                        company=spec.company,
                        segment=segment,
                        metric=metric,
                        period=period,
                    )
                )
    return plan


@dataclass(frozen=True)
class GridCellOutcome:
    company: str
    segment: str
    metric: str
    period: str
    origin: Literal["cache", "computed", "malfunction"]
    state: Literal["sourced", "flagged", "malfunction"]
    value: Optional[str]
    snippet_id: Optional[int]
    filename: Optional[str]
    page_number: Optional[int]
    source_string: Optional[str]
    matched_row_label: Optional[str]
    matched_col_header: Optional[str]
    engine: Optional[str]
    verify_mode: Optional[str]
    flag_reason: Optional[str]
    page_hints: tuple[int, ...]
    manual_refs: tuple[str, ...]


@dataclass(frozen=True)
class GridRunReport:
    cells: list[GridCellOutcome]


def run_grid(
    spec: GridSpec,
    *,
    corpus_db_path: Path,
    corpus_conn: sqlite3.Connection,
    results_conn: sqlite3.Connection,
    client: ModelClient,
    gemma_model: str,
    qwen_model: str,
    k: int = 5,
    force: bool = False,
    seed_path: Optional[str] = None,
    search_fn: Optional[Callable[..., Sequence[Hit]]] = None,
) -> GridRunReport:
    # 1. Startup, once
    create_results_table(results_conn)
    create_label_map_table(corpus_conn)

    if seed_path is not None:
        load_seed(corpus_conn, seed_path)

    if search_fn is None:
        from retrieval.search import search
        search_fn = search

    plan = build_grid_plan(spec)
    outcomes: list[GridCellOutcome] = []

    # 2. Per request in plan, in order
    for request in plan:
        # Cache check (keep-first)
        if not force:
            cursor = results_conn.cursor()
            cursor.execute(
                "SELECT state, value, snippet_id, filename, page_number, "
                "source_string, matched_row_label, matched_col_header, engine, "
                "verify_mode, flag_reason, page_hints, manual_refs "
                "FROM results WHERE company=? AND segment=? AND metric=? AND period=?",
                (request.company, request.segment, request.metric, request.period),
            )
            row = cursor.fetchone()
            if row is not None:
                (
                    state,
                    value,
                    snippet_id,
                    filename,
                    page_number,
                    source_string,
                    matched_row_label,
                    matched_col_header,
                    engine,
                    verify_mode,
                    flag_reason,
                    page_hints_str,
                    manual_refs_str,
                ) = row

                page_hints = tuple(json.loads(page_hints_str)) if page_hints_str else ()
                manual_refs = tuple(json.loads(manual_refs_str)) if manual_refs_str else ()

                outcomes.append(
                    GridCellOutcome(
                        company=request.company,
                        segment=request.segment,
                        metric=request.metric,
                        period=request.period,
                        origin="cache",
                        state=state,
                        value=value,
                        snippet_id=snippet_id,
                        filename=filename,
                        page_number=page_number,
                        source_string=source_string,
                        matched_row_label=matched_row_label,
                        matched_col_header=matched_col_header,
                        engine=engine,
                        verify_mode=verify_mode,
                        flag_reason=flag_reason,
                        page_hints=page_hints,
                        manual_refs=manual_refs,
                    )
                )
                continue

        # Retrieve, corpus-wide
        hits = search_fn(corpus_db_path, f"{request.metric} {request.period}", k=k)

        # Resolve
        try:
            res = resolve_cell(
                request,
                hits,
                conn=corpus_conn,
                client=client,
                gemma_model=gemma_model,
                qwen_model=qwen_model,
            )
        except CellMalfunction:
            outcomes.append(
                GridCellOutcome(
                    company=request.company,
                    segment=request.segment,
                    metric=request.metric,
                    period=request.period,
                    origin="malfunction",
                    state="malfunction",
                    value=None,
                    snippet_id=None,
                    filename=None,
                    page_number=None,
                    source_string=None,
                    matched_row_label=None,
                    matched_col_header=None,
                    engine=None,
                    verify_mode=None,
                    flag_reason=None,
                    page_hints=(),
                    manual_refs=(),
                )
            )
            continue

        # Persist (resolve-before-delete)
        if force:
            results_conn.execute(
                "DELETE FROM results WHERE company=? AND segment=? AND metric=? AND period=?",
                (request.company, request.segment, request.metric, request.period),
            )
            results_conn.commit()

        persist_result(results_conn, request, res)

        outcomes.append(
            GridCellOutcome(
                company=request.company,
                segment=request.segment,
                metric=request.metric,
                period=request.period,
                origin="computed",
                state=res.state,
                value=res.value,
                snippet_id=res.snippet_id,
                filename=res.filename,
                page_number=res.page_number,
                source_string=res.source_string,
                matched_row_label=res.matched_row_label,
                matched_col_header=res.matched_col_header,
                engine=res.engine,
                verify_mode=res.verify_mode,
                flag_reason=res.flag_reason,
                page_hints=res.page_hints,
                manual_refs=res.manual_refs,
            )
        )

    return GridRunReport(cells=outcomes)
