# PROJECT_STATE.md
*Last updated: 01 Aug 2026 (3D-fix SHIPPED — Phase 3 closed) · Update at every session closeout*

## Where we are
**Phase 3 is COMPLETE (firewall-green / count-sub-bar).** 3a value-recovery and Rule F narrative tightening are implemented, line-read, full-suite green (329/329), and committed at **`d3e3416`**. The confirming live run (`runs/3d3-aug01/`) landed exactly on projection: **14/17 both k, 0 wrong values, 0 malfunctions, 2/2 traps flagged, all results-DB checks green.** `gate_pass=False` is the **accepted disposition** (Decision 49): the three remaining misses are correct refusals; ≥15/17 is not reachable on this corpus without weakening locate or verify, which we refuse. **Next: Phase 4 (label-map write side + tabulation).**

Session headline: 3D-2's "0 wrong values" was partly the GHG malfunction masking a value the narrative gate would have sourced (`19.4`/`19.20` on the flattened p123 table). Rule F closed that fabrication path — it was **live in committed code** — and the live re-run proves GHG now flags with 0 wrong. The firewall thesis caught a real fabrication one layer up.

## What exists (all committed at d3e3416)
- **`ingest/` + `retrieval/`** — sealed (69 + 40 tests). 471 snippets, fts==vec==471, dim 768.
- **`extract/verify.py`** — the firewall. **Now carries Rule F** (`_PERIOD_TOKEN`/`_window_periods` + the ≤1-extra-period narrative gate). Table mode + row-subset untouched. Decision 41's narrative col-subset residual is **superseded** (Decision 48).
- **`extract/extract.py`** — locate layer. **Now carries 3a** (`_is_clean_numeric` + recovery routing): 1a blank-value+clean-numeric-source → FOUND recovered; 1b prose/blank source → NOT_FOUND carrying `located_context`; `found=false,value≠null` unchanged → CellMalfunction. `LocateResult` gained `located_context`.
- **`extract/ladder.py`** — decision layer. `CellResult.manual_refs` collected from 1b `located_context` (Gemma + both Qwen NOT_FOUND paths, deduped) and surfaced on both flag returns; `CellMalfunction.raw_response` threaded at all 3 raise sites; `results.manual_refs TEXT` column + persist. Decisions 37–42 stand.
- **`extract/client.py`**, **`extract/label_map_seed.json`** (`b1c71361…`) — unchanged.
- **`extract/acceptance.py`** — malfunction record now carries `raw_response`. **Known gap (my spec gap): the report.json question entry does NOT surface `manual_refs`** — the hint lives in `results_k*.db` only. Fold "surface manual_refs in Phase-4 exports" into Phase 4 (or a ~3-line acceptance report addition if wanted sooner).
- **Diagnostics/prototypes (committed):** `diag_inconsistent_capture.py`, `proto_3a_recovery.py`, `diag_ghg_1920_vs_194.py`, `proto_narrative_ruleF.py`, `diag_downstream226_reach.py` (+ `proto_narrative_period_tighten.py`, superseded by ruleF). `diag_fix2_headers.py` from earlier stands.
- **runs/3d2-jul25/** (the failing baseline) + **runs/3d3-aug01/** (the passing-firewall close).

## Sacred-file fingerprints (verify before trusting any agent-touched state)
Method A = `sed -e 's/[[:space:]]*$//' FILE | sha256sum`; Method B = plain. Pin valid only from the file on disk (Decision 30).
- **tests/extract/test_extract.py (A): 6c44fa8dec8577e3e314fc4d091c3650db979c4608e27e5c6f4c500aef572ba9  (re-pinned, 3D-fix)**
- **tests/extract/test_verify.py (A): 79daf20ac3dcac662faec23d966773901b055a1d99d87c6250ef33bb9d4dfab9  (re-pinned, 3D-fix)**
- **tests/extract/test_ladder.py (A): 956089e41325067dca97e879da0548a0d1da4361a9f759a63fb4cb7b27962783  (re-pinned, 3D-fix)**
- **tests/extract/test_acceptance_3d.py (A): 168a9fd8d61ef4d59f01566309afbdcb052a175abdea72a60e5ff3cfae382e2a  (re-pinned, 3D-fix)**
- extract/label_map_seed.json (A): b1c713616a661db5c036561466e0de6dc23d1cb0b71c80ab4b54176e0569255e
- tests/extract/test_verify_corpus.py (A): c79a13237e597e4a954099eae78419eb735bbc680e01d704dcd3bd1d73f9346b
- tests/extract/conftest.py v2 (A): 9a9e771e3078c247ae56bc8730070aed6c58ada3de913666315979f6ff56dd87
- tests/extract/test_verify_fix1.py (A): bb6aa81aee45dc83ba29c4ccc66fb9c568b696dd89f3f1686d7aedb118f3379f
- tests/extract/test_verify_fix2.py (A): 532cdb72e3742447f3b69d001cbb8906afbd3dd882a448d2c12095d3fa682aea
- tests/retrieval/ground_truth.json (B): cfef42cd68ed861927c1bf200c7b0c2902796b49b20db735aa40355dfb411e38

## Validated results (evidence, not assumptions)
- Full suite **329/329** clean terminal (26m45s). Frozen pins (conftest/fix1/fix2/corpus/seed/ground_truth) all held across the packet.
- **3D-3 live (Phase-3 close), both k:** 14/17, misses = {ghg_intensity_fy26, downstream_ebitda_per_tonne_q4fy26, novelis_ebitda_per_tonne_fy26_ar} (all correct refusals), **0 wrong, 0 malfunctions, 2/2 traps, checks green.** Sourced all correct incl. upstream 1,756 (3a live) and downstream 229 (stable). GHG did NOT source 19.4 — fabrication closed live. `manual_refs` live-confirmed in the DB (GHG row carries the 19.20 prose; clean not-founds carry []).
- **Diff line-read:** implementation matches the prototype-validated code verbatim on both firewall pieces; plumbing complete; `found=false,value≠null` still halts. The green run was circular (agent wrote tests+code) — acceptance rests on the independent line-read of both.

## Open threads
1. **Surface `manual_refs` in outputs** (my acceptance-report spec gap). Data is in `results_k*.db`; Phase-4 export is the natural place to surface per-cell hints. ~3-line acceptance.py addition if wanted in the report sooner.
2. **Locate-vs-verify period-anchoring asymmetry (Decision 49).** locate wants the period adjacent to the number; verify's ±300 window accepts it far away. On downstream_per_tonne locate is correctly stricter. Do not "fix" by relaxing locate or tightening verify. Candidate Phase-4+ work: period-proximity signal or a locate prompt passing the period more explicitly (firewall-touching).
3. **Phase-5 parsing: `AR-FY26.pdf` p123 GHG table parses as ZERO tables** (flattened) — what enabled the fabrication. Correct parsing would let table-mode confidently source 19.4 (still wrong vs GT 19.20), so parsing alone is NOT a fix; the metric is genuinely ambiguous (`#`-footnoted table 19.4 vs narrative 19.20). Revisit GHG ground truth in Phase 5.
4. **Phase 4 re-run/upsert policy** (Decision 43) — production re-runs collide with `UNIQUE(company,segment,metric,period)`.
5. Same-label cross-segment / segment attribution → Phase 4 (confirmed NOT the downstream_per_tonne cause).
6. Vocabulary dup in `verify.py` (parse_value vs narrative pattern; note `_is_clean_numeric` reuses parse_value) — consolidate opportunistically.
7. Investor-deck + BRSR parse quality → Phase 5. Re-run `diag_fix2_headers.py` after any parse change.
8. **Repo hygiene:** `corpus.db` was committed (regenerable) — consider `.gitignore`. Keep `runs/` result DBs as evidence.
9. **Gemma-12B A/B (parked, post-Phase-3).** Re-run acceptance with `--gemma gemma4:12b`, identical gate; watch for more `inconsistent` shapes and trap breaches. (Note: 12B is present in `ollama ls`.)

## Notion
Owes the whole 3D layer + 3D-fix. Lead the write-up with: **3D-2's "zero wrong values" was partly the GHG malfunction masking a value the narrative gate would have sourced; Rule F closed a fabrication path live in committed code, and the 3D-3 re-run proved it (0 wrong, GHG flags).** Plus 3a recovery routing (D47), Rule F + superseded residual (D48), the 14/17 disposition + locate/verify asymmetry (D49), and `manual_refs` as human-triage hints.
