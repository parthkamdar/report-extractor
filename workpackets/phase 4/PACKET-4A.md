# PACKET 4A — Grid driver + caching / upsert (`extract/grid.py`)

**Phase 4, packet 1 of 4.** Implements the metric×period sweep that drives the
sealed `resolve_cell` / `persist_result` over a whole grid, with an idempotent
keep-first cache and a `--force` re-extract path. This is the Decision-43
resolution in code.

Per-packet human+architect review (Phase 3+ rule). You implement `extract/grid.py`
to pass the architect-provided `tests/extract/test_grid.py`. **Do not modify the
test file, or any file listed under "Do not touch".**

---

## 1. Objective

Turn a request — company + a list of `(segment, metric)` cells + a list of periods —
into a resolved grid, one cell at a time, reusing prior results when present and
re-extracting only on demand. No ground truth anywhere on this path (Decision 36):
the grid is driven purely by the caller's metric/segment/period list plus the
curated label-map seed.

---

## 2. Deliverable

- **New file:** `extract/grid.py`
- **Provided, do not edit:** `tests/extract/test_grid.py` (architect-owned, sacred)

No other files change.

---

## 3. Inviolable constraints

Project principles that this packet must not violate:

1. **LLM locates; deterministic code decides.** You call `resolve_cell` — you do
   **not** add any new trust logic, and you do not touch `verify.py` / `extract.py`
   / `ladder.py`.
2. **Flag, don't fabricate.** Every persisted cell is exactly `sourced` or
   `flagged`, produced by `resolve_cell`. The driver never invents a value, never
   downgrades a flag to a value, never writes a malfunction as a result.
3. **No ground-truth input.** `grid.py` must not import, read, or reference
   `ground_truth.json` or any `expected`/`distractors` field. (Structurally tested.)
4. **All state in SQLite**, plain debuggable Python, no agent frameworks.

### Do not touch
`extract/ladder.py`, `extract/verify.py`, `extract/extract.py`,
`extract/acceptance.py`, `extract/client.py`, `retrieval/`, `ingest/`, any file
under `tests/` other than by the architect. In particular **`persist_result` is
reused as-is** — the cache/force logic lives entirely in `grid.py`.

---

## 4. Interface contract

All types below are new in `extract/grid.py`. Reuse existing types from
`extract.ladder` (`CellRequest`, `CellResult`, `CellMalfunction`, `resolve_cell`,
`persist_result`, `create_results_table`, `load_seed`, `lookup_variants`) and
`retrieval.search` (`search`) — do not redefine them.

### 4.1 Inputs

```python
@dataclass(frozen=True)
class GridSpec:
    company: str
    cells: Sequence[tuple[str, str]]   # (segment, metric) pairs
    periods: Sequence[str]
```

`GridSpec` has **no** field derived from ground truth. (Tested structurally.)

### 4.2 Plan

```python
def build_grid_plan(spec: GridSpec) -> list[CellRequest]:
    ...
```

- Cartesian product: for each `(segment, metric)` in `spec.cells`, for each
  `period` in `spec.periods`, one `CellRequest(company=spec.company,
  segment=segment, metric=metric, period=period)`.
- **Dedupe** on `(segment, metric, period)`, preserving first-occurrence order
  (cells outer, periods inner). Duplicate cells and duplicate periods collapse.
  This is the guard against two plan rows colliding on the `results`
  `UNIQUE(company,segment,metric,period)` key.
- Takes `GridSpec` only. No other parameter.

### 4.3 Outputs

```python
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
```

- `origin="cache"` → served from an existing `results` row, **zero model calls**.
  `state` is whatever the cached row holds (`sourced`/`flagged`).
- `origin="computed"` → freshly resolved this run and persisted.
- `origin="malfunction"` → `resolve_cell` raised `CellMalfunction`; **nothing
  persisted**; `state="malfunction"`, `value=None`, provenance fields `None`.

### 4.4 Runner

```python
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
    ...
```

Startup, once:
1. `create_results_table(results_conn)` — unconditional, so cache reads and count
   queries are safe even on a run that only malfunctions.
2. If `seed_path` is not `None`: `load_seed(corpus_conn, seed_path)`.
3. If `search_fn is None`: `from retrieval.search import search; search_fn = search`.
4. `plan = build_grid_plan(spec)`.

Per `request` in `plan`, in order:

1. **Cache check (keep-first).** If `not force`, look up an existing `results`
   row by `(company, segment, metric, period)`. If present → emit a
   `GridCellOutcome` with `origin="cache"` reconstructed from that row, and
   **continue** (no search, no model call, no write).
2. **Retrieve, corpus-wide.** `hits = search_fn(corpus_db_path, f"{request.metric} {request.period}", k=k)`.
   **Do not pass `document=`** — production does not know which file holds the
   value; retrieval ranks across the whole corpus and locate's rule-2 refuses
   wrong-period/wrong-doc pages.
3. **Resolve.**
   ```python
   try:
       res = resolve_cell(request, hits, conn=corpus_conn, client=client,
                          gemma_model=gemma_model, qwen_model=qwen_model)
   except CellMalfunction:
       # emit origin="malfunction", state="malfunction"; DO NOT delete, DO NOT persist
       continue
   ```
4. **Persist (resolve-before-delete).** Only after a successful `resolve_cell`:
   - if `force`: `DELETE FROM results WHERE company=? AND segment=? AND metric=? AND period=?`
   - then `persist_result(results_conn, request, res)`
   - emit `origin="computed"`, state = `res.state`.

   The delete happens **only** on the force path and **only** after a successful
   resolve, so a malfunction on a force re-run leaves any prior good row intact.

### 4.5 Query and k

- Query string is exactly `f"{metric} {period}"` (Phase-2 proven pattern; same as
  `acceptance.py`).
- `run_grid` takes a **single** `k`. Production runs one k → one `results.db` →
  the `UNIQUE` key holds and the cache is coherent. (The per-k `results_k*.db`
  split in `acceptance.py` was an acceptance-only workaround for running k=3 and
  k=5 together; it does not belong here.)

---

## 5. Semantics notes (rationale, so you don't "improve" these)

- **Keep-first caches both `sourced` and `flagged`.** A run is deterministic given
  the corpus, so re-running an unchanged corpus should not re-spend model budget
  on cells that already have an answer *or* an honest flag. `--force` is the
  escape hatch for (a) corpus changes and (b) temp-0 non-determinism (Decision 45
  observed a cell flip source↔malfunction on identical input).
- **Force replaces on any successful resolve, including `sourced → flagged`.**
  `force` means "recompute and take the fresh answer." Preserving old good values
  under force is deliberately *not* done here (it would add hidden state, bad for a
  provenance tool); it's noted as a possible later refinement, not this packet.
- **Malfunctions never persist and auto-retry.** Because a malfunction leaves no
  row, the next non-force run re-attempts it — correct by construction.
- **No `FileExistsError` guard.** `acceptance.py` refuses to overwrite a results DB
  because there it is frozen evidence. Here `results.db` is a living cache meant to
  be reused across runs; the guard would defeat the whole point.

---

## 6. Decisions this packet touches

- **Decision 43 (resolved here):** one `results.db` per run + keep-first cache +
  `--force` INSERT-OR-REPLACE-by-delete. Per-k DBs retire to acceptance-only. The
  broader production re-run/upsert-history question (keep-best vs. history table)
  remains a named Phase-4 thread, **not** solved here.
- **Decision 36 (upheld):** no ground-truth field reaches this path; enforced
  structurally by `test_no_ground_truth_input_structural`.
- **Decision 40 (upheld):** the test fixture builds its corpus DB from
  `ingest.store.ensure_schema` + the real insert helpers, never a hand-rolled
  schema.
- **Decision 5 (respected, with a noted deferral):** results stay in a separate
  `results.db` connection rather than folded into the corpus file — true
  single-file would introduce concurrent WAL read+write on one file, an untested
  interaction I won't add in the same packet that introduces caching. Consolidation
  is a deferred cleanup.

---

## 7. Acceptance

**Pass `tests/extract/test_grid.py` — all tests.** These run against a scripted
fake client and a fake `search_fn`; **no live model, no Ollama, no network.**

### Agent test scope (Decision 35 — standing rule)
Run **only** `pytest tests/extract/test_grid.py`. Do **not** run the full suite,
and do **not** run the ingest suite (it crashes the machine under the agent). The
full-suite run is the user's job, from a clean terminal, after your session closes.

### Report requirements (Decision 29 freeze + evidence)
Your "done" report must include, all generated inside your own session:
1. `git status --porcelain` captured at task start **and** immediately before you
   report done.
2. The pasted output of `pytest tests/extract/test_grid.py`.
3. The `git diff` attached **as a file**, not summarised in prose.
4. Confirmation you did not edit `tests/extract/test_grid.py` or any "Do not touch"
   file.

If any gate seems wrong, **halt to `BLOCKED.md`** — do not edit the test or any
checked artifact to make it pass (Decision 25), and never run `git reset`.

### After the agent (architect, then user)
- Architect computes the Method-A pin for `tests/extract/test_grid.py` **from the
  file on disk** and records it in PROJECT_STATE (Decision 30 — pin from disk, not
  from this draft).
- Architect line-reads the `git diff` regardless of green tests (Decision 40 — the
  gate is evidence about tests, not code correctness).
- User runs the full suite from a clean terminal; that result is the acceptance
  evidence (Decision 35).
