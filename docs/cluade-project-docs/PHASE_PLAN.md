# PHASE_PLAN.md
*One phase = one chat. Update status at closeout. Statuses: pending / in-progress / done / deferred.*

## Phase 0 — Validation ✅ done
Spikes 0 & 1. Parsing floor PASS; engine = Gemma 26B; architecture validated.

## Phase 1 — Evidence store (Stages 1–2) ✅ done (18 Jul 2026)
`ingest/` package, 69-test suite, sidecar convention. Runtime ~25 min; crashes under Antigravity — never run inside an agent session (Decision 35).

## Phase 2 — Retrieval (Stage 3) ✅ done (19 Jul 2026)
`retrieval/` + `tests/retrieval/` (40 tests) + canonical ground truth. RRF over 4 voters × TABLE_BOOST 1.15 + champion promotion. 17/17 at k=5 AND k=3.

## Phase 3 — Locate + Verify (Stages 4–5) · **in-progress** (per-packet review; started 23 Jul)
Packet ledger:
- **3A — extract/verify.py** ✅ COMPLETE (24 Jul, 91ee87c).
- **3B — extract/extract.py** ✅ COMPLETE (24 Jul, 38bffc8).
- **3C — extract/ladder.py + persistence** ✅ COMPLETE (25 Jul, fefe714).
- **3C-FIX-2 — period constrains column** ✅ COMPLETE (25 Jul, 30e905f).
- **Seed prerequisite** ✅ DONE (25 Jul, 30e905f). `label_map_seed.json`, pinned `b1c71361…`.
- **3D-1 — acceptance runner** ✅ COMPLETE (25 Jul, 620c36a). 21 tests.
- **3D-2 — live run** ✅ EXECUTED (25 Jul); gate FAILED honestly. k=3 13/17, k=5 12/17; 2/2 traps flagged; 0 wrong; checks green. Dominant cause: `inconsistent: found=true, value=blank` halting cells.
- **3D-fix (DIAGNOSIS + PROTOTYPES)** ✅ **DONE (25 Jul).** Decisions 47–49. Root-caused the malfunctions (benign value-field stumble, value in `source_string`), validated **3a recovery** (correct + trap-safe) and **Rule F narrative tightening** (fixes a live fabrication — flattened GHG table sourcing 19.4/19.20 — with 0 regressions), and proved the residual misses are correct refusals. **Disposition (owner): Phase 3 closes at 14/17 both k, firewall-green / count-sub-bar; ≥15/17 not reachable without weakening locate/verify (refused).**
- **PACKET-3D-FIX (implementation)** ⏳ **NEXT — the last Phase-3 build.** Antigravity implements, from `PACKET-3D-FIX.md` + acceptance tests, per-packet review:
  - `extract.py`: `_is_clean_numeric` + 3a recovery routing (1a→FOUND recovered; 1b→NOT_FOUND carrying `located_context`; `found=false,value≠null`→unchanged malfunction).
  - `verify.py`: Rule F narrative period tightening; supersede + re-pin `test_verify_narrative_col_tokens_remain_subset`.
  - `ladder.py`: collect `located_context` → `CellResult.manual_refs`; `CellMalfunction` carries `raw_response`; results schema gains `manual_refs`.
  - `acceptance.py`: `raw_response` into the malfunction record (thread 2).
  - Then **user re-runs 3D-2** from a clean terminal (Ollama up). Expected: **14/17 both k, 0 wrong, 2/2 traps, checks green.** On confirmation → Phase 3 **done**, recorded "firewall-green / count-sub-bar (14/17), Decision 49."

Known limitations (measured, accepted): flattened multi-year tables (e.g. AR p123 GHG) can't be period-bound in narrative → correctly flag (Rule F). BRSR/flattened parse quality → Phase 5. Locate is stricter than verify on period anchoring → thread 2, Phase 4+.

## Phase 4 — Label map + Tabulation (Stages 6–7) · pending
**Unblocked once PACKET-3D-FIX ships + re-run confirms 14/17.** Adds the label-map *write* side + tabulation: confirm-once CLI; pandas grid; CSV/XLSX export with per-cell provenance (including flagged cells' `manual_refs`); derived metrics (Python only, reserved `results.state='derived'`). **Must resolve the re-run/upsert policy (Decision 43).** Carries the segment-attribution work (thread 5) and can revisit the locate/verify period-anchoring asymmetry (thread 2).
Acceptance: full 2-quarter Hindalco grid for ~8 metrics, every cell sourced/derived/flagged; flagged cells list page hints + manual refs; second run answers from cache/label-map without model calls where mapped.

## Phase 5 — Corpus expansion + investor decks · pending
Investor presentations; parsing-floor check; OCR only if image pages appear; extend to 8–12 quarters + a second company. **Fix AR p123-style flattened multi-year tables (thread 3) and revisit GHG ground truth (19.4 table vs 19.20 narrative).** Re-run `diag_fix2_headers.py` after any parse change.
Acceptance: one full 12-quarter Hindalco grid; one 4-quarter grid for company #2.

## Phase 6 — Acquisition automation · deferred
Screener document-link scraping + throttled BSE/NSE fetch, aggressive caching. Only after 1–5 prove the pipeline.

## Phase 7 — UI · deferred
FastAPI seam (~4 endpoints) + React click-to-source table. Streamlit fallback.
