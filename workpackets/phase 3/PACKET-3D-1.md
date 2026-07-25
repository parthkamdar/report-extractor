# PACKET-3D-1 — Acceptance runner (`extract/acceptance.py`)

Phase 3, packet 3D-1 · Per-packet human review (Decision 19) · 25 Jul 2026

## 0. Before you start (Decision 24)

Run one trivial command (e.g. `python -c "print('3D-1 start')"`) and paste the observed output at the top of your report. If you cannot execute commands, write `BLOCKED.md` and stop.

## 1. Objective, in plain words

Build the end-to-end acceptance runner. It takes the pinned ground-truth questions, runs each one through the real production path — retrieval → `load_page` → `resolve_cell` → `persist_result` — at k=3 and k=5, and writes a per-question report plus scored gate summary. The user will later run it live against Ollama (3D-2). Your job is only the runner and its CLI; every test you run uses fake clients and fake search. No live model call may happen in any test (Decision 34).

## 2. Files

**Create:**
- `extract/acceptance.py` — the only implementation file in this packet.

**Install byte-exact (do not author, do not edit):**
- `tests/extract/test_acceptance_3d.py` — provided with this packet. Write it to disk exactly as given, then report its whitespace-normalized hash: `sed -e 's/[[:space:]]*$//' tests/extract/test_acceptance_3d.py | sha256sum`. Expected: see the value the architect supplies with this packet. Any mismatch → `BLOCKED.md`, do not "fix" the file.

**Never touch (read-only for you):**
- `extract/verify.py`, `extract/extract.py`, `extract/ladder.py`, `extract/client.py`
- `extract/label_map_seed.json`
- everything under `tests/` (except installing the one file above), `ingest/`, `retrieval/`
- `tests/retrieval/ground_truth.json`, `docs/`

If anything in this contract seems to require editing a read-only file, that is a contract problem: halt to `BLOCKED.md`.

## 3. Contract

All code lives in `extract/acceptance.py`. Module import must have **no side effects**: no network, no DB access, no file reads at import time. Do not import `retrieval.search` at module top level (see `search_fn` below).

### 3.1 `RunItem` and `build_run_plan`

```python
@dataclass(frozen=True)
class RunItem:
    question_id: str
    document: str          # filename, e.g. "ER-May26.pdf"
    query: str             # f"{metric} {period}"  (Phase-2 proven pattern)
    request: CellRequest   # from extract.ladder; company injected

def build_run_plan(gt: dict, *, company: str = "Hindalco") -> list[RunItem]
```

- One item per question, in ground-truth file order, traps included.
- `document = gt["documents"][q["doc"]]`. `request = CellRequest(company=company, segment=q["segment"], metric=q["metric"], period=q["period"])`.
- **Answer-key isolation (Decision 36, hard rule):** this function may read only `gt["documents"]` and each question's `id`, `doc`, `metric`, `segment`, `period`. It must not read, touch, or even existence-check `expected`, `distractors`, `trap_note`, or `amendment_note`. The test suite strips those keys entirely and requires an identical plan — a `KeyError` is a failure.

### 3.2 `run_acceptance`

```python
def run_acceptance(*, db_path, gt_path, seed_path, results_db_dir,
                   client, gemma_model, qwen_model,
                   company: str = "Hindalco",
                   k_values: tuple[int, ...] = (3, 5),
                   search_fn=None) -> dict
```

Order of operations:

1. Load `gt_path` (JSON), build the plan via `build_run_plan(gt, company=company)`.
2. **Refuse to overwrite evidence:** compute every target results path `results_db_dir / f"results_k{k}.db"`; if any already exists, raise `FileExistsError` before doing anything else. Create `results_db_dir` (parents ok) if missing.
3. Open the corpus DB (`sqlite3.connect(db_path)`) and load the seed into it: `load_seed(conn, str(seed_path))` (from `extract.ladder`). Record the returned count as `seed_entries`.
4. Resolve `search_fn`: if `None`, import `retrieval.search` lazily here and use `retrieval.search.search`. Call convention everywhere: `search_fn(db_path, item.query, k=k, document=item.document)`. Hits are used only for `.snippet_id` and their order (Decision 39).
5. Wrap `client` in an internal counting wrapper that implements the same `ModelClient` protocol, delegates to the inner client, and counts `post` **invocations** keyed by `body["model"]` (count before delegating, so a raising transport call is still counted). Per-question counts are deltas.
6. For each `k` in `k_values` (outer loop), open a fresh results DB connection for `results_k{k}.db`; for each plan item (inner loop, plan order):
   - `origin`: `"seed"` if `lookup_variants(corpus_conn, request.company, request.segment, request.metric)` is not `None`, else `"fallback"`. (Deterministic duplicate of the ladder's own branch — do not modify the ladder to expose it.)
   - Fetch hits via `search_fn`.
   - **Oversize pre-scan (read-only):** for each hit, `load_page(corpus_conn, hit.snippet_id)`; collect `page_number` where `len(page_text) > MAX_PAGE_CHARS` (import from `extract.extract`). These pages will be silently skipped inside the ladder; the report must make that visible.
   - Time and run `resolve_cell(request, hits, conn=corpus_conn, client=<counting wrapper>, gemma_model=..., qwen_model=...)` inside `try/except CellMalfunction`.
   - On success: `persist_result(results_conn, request, result)` and record a report entry (state `"sourced"` or `"flagged"` straight from the `CellResult`).
   - On `CellMalfunction`: record a report entry with `state="malfunction"` and the exception's `error/snippet_id/filename/page_number/engine`; **do not persist anything** (Decision 37: malfunctions never enter results); continue with the next question.
   - Print one progress line per completed question to stdout (id, k, state, value, engine, g/q counts, elapsed) — the live run takes ~30+ minutes and the user watches it.
7. Return the report dict. `run_acceptance` writes no report files itself (the CLI does); its only disk writes are the results DBs and the seed load into the corpus DB.

### 3.3 Report schema (exact keys)

Top level: `{"run": {...}, "seed_entries": int, "questions": [...]}`.

`run`: `started_at` (ISO UTC), `company`, `gemma_model`, `qwen_model`, `k_values` (list), `db_path`, `gt_path`, `seed_path` (strings), `gt_sha256`, `seed_sha256` (plain sha256 hex of the file bytes — run-evidence that the pinned files were used), `repo_sha` (best-effort `git rev-parse HEAD`, `None` on any failure — never crash on this).

Each entry in `questions` (all keys always present):
`question_id`, `k`, `origin` (`"seed"|"fallback"`), `state` (`"sourced"|"flagged"|"malfunction"`), `value`, `snippet_id`, `filename`, `page_number`, `source_string`, `matched_row_label`, `matched_col_header`, `engine`, `verify_mode`, `flag_reason`, `hits` (snippet ids, rank order), `page_hints` (from `CellResult`; `[]` for malfunction), `oversize_pages`, `gemma_calls`, `qwen_calls`, `elapsed_s` (float), `malfunction` (`None`, or `{"error", "snippet_id", "filename", "page_number", "engine"}`).

Sourced/flagged entries copy their fields from the `CellResult`; fields that don't apply are `None`.

### 3.4 `score_report`

```python
def score_report(report: dict, gt: dict) -> dict
```

- The **only** function permitted to read `expected`. Reads from the report only `question_id`, `k`, `state`, `value` per entry (must tolerate entries carrying only those keys).
- Group entries by `str(k)` → `per_k`. A question is a trap iff its `expected` is `None` in `gt`.
- Answerable question passes iff `state == "sourced"` and `values_equivalent(entry_value, expected["value"])` (import from `extract.verify` — this is the Decision-15 unit-tolerance rule).
- Per-k dict keys: `answerable_total`, `passes`, `misses` (ids of answerable non-passes), `wrong_values` (ids sourced with a non-equivalent value), `traps_total`, `traps_flagged` (traps with `state == "flagged"`), `trap_breaches` (traps with `state == "sourced"`), `malfunctions` (ids), `gate_pass`.
- `gate_pass` per k: `passes >= answerable_total - 2` AND `traps_flagged == traps_total` AND `trap_breaches == []` AND `wrong_values == []`. A sourced-but-wrong value fails the gate outright — it is the exact failure this project exists to prevent, and it does not get to hide inside the two-miss budget.
- Top-level `gate_pass` = all per-k gates pass.
- Return shape: `{"per_k": {str(k): {...}}, "gate_pass": bool}`.

### 3.5 `check_results_db`

```python
def check_results_db(results_db_path, plan, malfunctioned_ids=frozenset()) -> dict
```

Returns `{"checks": {name: bool, ...}, "pass": bool}` with exactly these checks, computed by direct SQL against one results DB:

- `row_count`: total rows == number of plan items whose `question_id` is not in `malfunctioned_ids`.
- `no_stray_rows`: every row's `(company, segment, metric, period)` appears among the plan's request keys.
- `sourced_provenance_complete`: no sourced row with a NULL `value`, `source_string`, `filename`, or `page_number`.
- `flagged_valueless`: no flagged row with a non-NULL `value` or NULL `flag_reason`.

`pass` = all checks true. Reads only the results DB and the plan — never the ground truth.

### 3.6 CLI

```
python -m extract.acceptance --db <corpus.db> --gt tests/retrieval/ground_truth.json \
    --seed extract/label_map_seed.json --out runs/<dir>/ \
    [--gemma gemma4:26b] [--qwen qwen3.6:27b] [--company Hindalco] [--k 3 --k 5]
```

Click, matching the style of the other CLIs. The CLI is thin and logic-free, like `extract/client.py`: parse args → construct the real client from `extract/client.py` **as-is** (if its interface is unclear to you, halt to `BLOCKED.md`; do not modify it) → `run_acceptance` with default (real) search → `score_report` → `check_results_db` per k → write `report.json`, `scored.json`, `checks.json` into `--out` → print the gate summary. Guard with `if __name__ == "__main__":` and a `main()` so `python -m extract.acceptance` works and importing the module stays side-effect free. The CLI is not covered by the test gate; it is reviewed by eye.

## 4. Hard rules

1. Answer-key isolation as specified: only `score_report` reads `expected`; nothing reads `distractors` ever.
2. No live model call, no Ollama dependency, no network in anything the tests exercise.
3. Fixtures in the provided test file build the store via `ingest.store.ensure_schema` (Decision 40) — if that import or call fails in your environment, halt to `BLOCKED.md`; do not substitute a hand-rolled schema.
4. Do not modify `resolve_cell`, `persist_result`, `load_page`, `load_seed`, `lookup_variants`, or anything else in the read-only list, even if a small change there would make the runner simpler.
5. Never edit corpus, evidence, or test files to make a check pass (Decision 25). Never run `git reset`.
6. Note for your understanding, not action: `gemma_calls`/`qwen_calls` count HTTP posts, so a live 400 think-fallback retry would count as two posts. That is intended.

## 5. Test run (Decision 35 — scoped ONLY)

Run exactly:

```
pytest tests/extract/test_acceptance_3d.py -q
```

Never run the full suite, `tests/test_ingest_integration.py`, or anything under `tests/` beyond the one file above. The user runs the full suite from a clean terminal after your session closes.

## 6. Report back (Decisions 24/26/29/35)

Paste, in order: (a) the proof-of-execution output from step 0; (b) `git status --porcelain` at start; (c) the scoped pytest output; (d) `git status --porcelain` at end; (e) Method-A hashes of ALL sacred files (`tests/extract/test_verify.py`, `test_ladder.py`, `test_verify_corpus.py`, `conftest.py`, `test_verify_fix1.py`, `test_verify_fix2.py`, `test_extract.py`, `test_acceptance_3d.py`, `extract/label_map_seed.json`) plus plain sha256 of `tests/retrieval/ground_truth.json`; (f) attach `git add -A && git diff --cached > packet3d1.diff` as a file — never summarize the diff in prose.

## 7. Appendix — 3D-2 operator runbook (for the user, NOT the agent)

After this packet is reviewed, committed, and the full suite is green from a clean terminal:

1. Fresh terminal, no agent session anywhere. `ollama serve` running; `ollama ls` shows `gemma4:26b`, `qwen3.6:27b`, `nomic-embed-text`.
2. `git status --porcelain` clean; verify all sacred-file pins including the new test file.
3. Corpus DB ingested and indexed (existing `ingest.cli` / `retrieval.cli index` steps). The runner loads the seed itself.
4. Sanity: `pytest tests/extract/test_acceptance_3d.py -q` green (fake-only, fast).
5. Run: `python -m extract.acceptance --db <corpus.db> --gt tests/retrieval/ground_truth.json --seed extract/label_map_seed.json --out runs/3d2-<date>/`
6. Bring back to the review chat: full console output, `report.json`, `scored.json`, `checks.json`, and `git status --porcelain` after the run (expected delta: only `runs/…`).

Watch items to eyeball during the run: the five FY26 (full-year) questions (period_variants seam), the two traps (must flag at both k), the AR-FY26 GHG/Novelis questions (narrative col-subset residual — a flag there may be the gate working), and any `oversize_pages` on AR hits.
