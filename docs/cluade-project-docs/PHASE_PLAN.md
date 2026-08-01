# PHASE_PLAN.md
*One phase = one chat. Update status at closeout. Statuses: pending / in-progress / done / deferred.*

## Phase 0 — Validation ✅ done
Spikes 0 & 1. Parsing floor PASS; engine = Gemma 26B; architecture validated.

## Phase 1 — Evidence store (Stages 1–2) ✅ done (18 Jul 2026)
`ingest/` package, 69-test suite, sidecar convention. Runtime ~25 min; crashes under Antigravity — never run inside an agent session (Decision 35).

## Phase 2 — Retrieval (Stage 3) ✅ done (19 Jul 2026)
`retrieval/` + `tests/retrieval/` (40 tests). RRF over 4 voters × TABLE_BOOST 1.15 + champion promotion. 17/17 at k=5 AND k=3.

## Phase 3 — Locate + Verify (Stages 4–5) ✅ **done (01 Aug 2026, `d3e3416`) — firewall-green / count-sub-bar (14/17), Decision 49**
Packet ledger: 3A (91ee87c) · 3B (38bffc8) · 3C (fefe714) · 3C-FIX-2 (30e905f) · seed (30e905f) · 3D-1 (620c36a) · 3D-2 live (gate failed honestly, Decision 45) · **3D-fix (`d3e3416`)**.
- **3D-fix delivered:** 3a value-recovery (extract.py), Rule F narrative period tightening (verify.py, supersedes Decision 41 residual), `manual_refs` + malfunction `raw_response` (ladder.py/acceptance.py). Decisions 47–49. Diagnosed instrument-first + prototype-first; implementation line-read against the diff (the green run was circular — agent wrote tests+code).
- **Close evidence (3D-3 live, both k):** 14/17, **0 wrong, 0 malfunctions, 2/2 traps, checks green.** The `inconsistent` malfunction class is eliminated (was 2–3 per k in 3D-2). GHG fabrication path closed live (flags, does not source 19.4). Full suite 329/329 clean terminal.
- **Accepted disposition (Decision 49):** the three misses (GHG flattened-table, novelis un-confirmable, downstream_per_tonne period-not-anchored) are correct refusals; ≥15/17 not reachable without weakening locate/verify — refused. `gate_pass=False` stands as firewall-green, not a bug.
- **Known residual (my spec gap):** `manual_refs` are written to `results_k*.db` but not surfaced in `report.json`; fold into Phase-4 export.

## Phase 4 — Label map + Tabulation (Stages 6–7) · **pending (unblocked)**
Adds the label-map *write* side + tabulation: confirm-once CLI; pandas grid; CSV/XLSX export with per-cell provenance **including flagged cells' `manual_refs`** (closes the 3D-fix residual); derived metrics (Python only, reserved `results.state='derived'`). **Must resolve the re-run/upsert policy (Decision 43).** Carries segment-attribution (thread 5) and may address the locate/verify period-anchoring asymmetry (Decision 49).
Acceptance: full 2-quarter Hindalco grid ~8 metrics, every cell sourced/derived/flagged; flagged cells list page hints + manual refs; second run answers from cache/label-map without model calls where mapped.

## Phase 5 — Corpus expansion + investor decks · pending
Investor presentations; parsing-floor check; OCR only if image pages appear; extend to 8–12 quarters + a second company. **Fix AR p123-style flattened multi-year tables (thread 3) and revisit GHG ground truth (19.4 table vs 19.20 narrative).** Re-run `diag_fix2_headers.py` after any parse change.
Acceptance: one full 12-quarter Hindalco grid; one 4-quarter grid for company #2.

## Phase 6 — Acquisition automation · deferred
Screener document-link scraping + throttled BSE/NSE fetch, aggressive caching. Only after 1–5 prove the pipeline.

## Phase 7 — UI · deferred
FastAPI seam (~4 endpoints) + React click-to-source table. Streamlit fallback.
