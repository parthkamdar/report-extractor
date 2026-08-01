# PROJECT_STATE.md
*Last updated: 25 Jul 2026 (3D-fix session — diagnosed, prototyped, disposition set) · Update at every session closeout*

## Where we are
**Phase 3 nearly complete. The 3D-fix diagnosis is DONE and its two fixes (3a recovery + Rule F narrative tightening) are PROTOTYPE-VALIDATED but NOT yet in shipped code. Disposition is set (owner call): Phase 3 closes at 14/17 both k — "firewall-green / count-sub-bar" — with all three remaining misses confirmed correct refusals.** The one remaining build step is **PACKET-3D-FIX** (Antigravity: implement 3a + Rule F + the 1b manual-reference plumbing + `raw_response` into the malfunction record; per-packet review), then a confirming 3D-2 re-run that should show **14/17 both k, 0 wrong, 2/2 traps, all checks green**. The ≥15/17 bar is not reachable on this corpus without weakening locate or verify (Decision 49); we do not.

The session's headline finding: 3D-2's "0 wrong values" was **partly luck** — the GHG malfunction was masking a value the narrative gate would have waved through (`19.4`/`19.20` on the flattened p123 table). Rule F closes that fabrication path, which was **live in committed code**. This is the firewall thesis catching itself one layer up.

## What exists
- **`ingest/` + `retrieval/`** — sealed, unchanged (69 + 40 tests). Store schema unchanged. Live corpus DB: `python -m ingest.cli ingest docs/ --db corpus.db` → `python -m retrieval.cli index corpus.db --rebuild` → 471 snippets, fts==vec==471, dim 768.
- **`extract/verify.py`** (3A+FIX-1+FIX-2+3C-FIX-2) — the firewall. **Rule F not yet applied** (that's PACKET-3D-FIX). Current narrative col-subset residual (Decision 41) is the one Rule F supersedes; it is proven to *fabricate* on flattened tables (Decision 48), so verify.py is the load-bearing edit of the next packet.
- **`extract/extract.py`** (3B+FIX-1) — locate layer. **3a recovery not yet applied.** Live behaviour now fully characterised: `inconsistent: found=true, value=blank` is a benign value-field stumble with the located value in `source_string` (Decision 47), NOT a broken model.
- **`extract/client.py`** — 11 lines; live-exercised, `.post()` seam holds.
- **`extract/ladder.py`** (3C+FIX-1+3C-FIX-2) — decision layer. Decisions 37–42 stand. **Gains `manual_refs` + malfunction `raw_response` in PACKET-3D-FIX.** Live-confirmed: seed read-path load-bearing.
- **`extract/label_map_seed.json`** — sacred, pinned `b1c71361…`. Unchanged.
- **`extract/acceptance.py`** — 3D-1 runner, committed `620c36a`. **Gains `raw_response` in the malfunction record (thread 2) in PACKET-3D-FIX.**
- **Diagnostics + prototypes this session (kept, `diagnostics/` — decide commit at packet close):**
  - `diag_inconsistent_capture.py` — live; captured the 5 malfunctions' raw bytes (Decision 47 evidence). Reuses the shipped `resolve_cell` via a LoggingClient.
  - `proto_3a_recovery.py` — live, self-check gated; validated 3a correctness + trap safety.
  - `diag_ghg_1920_vs_194.py` — no-model; found the flattened-table fabrication (Decision 48 evidence).
  - `proto_narrative_ruleF.py` — no-model; validated Rule F (0 regressions) + read watch-item flag_reasons.
  - `diag_downstream226_reach.py` — live; proved downstream_per_tonne 226 is an honest locate miss (Gemma+Qwen NOT_FOUND 8/8, period not locally anchored).
- **runs/3d2-jul25/** — `results_k{3,5}.db` + `report.json` (the report carries per-question `flag_reason`, `hits`, and malfunction dicts — used no-model this session to root-cause both watch-items).

## Sacred-file fingerprints (verify before trusting any agent-touched state)
Method A = `sed -e 's/[[:space:]]*$//' FILE | sha256sum`; Method B = plain `sha256sum`. A pin is valid only when computed from the file on disk (Decision 30).
**PACKET-3D-FIX will re-pin: `test_verify.py` (Rule F tests + superseded narrative residual test), `test_extract.py` (3a), `test_ladder.py` (manual_refs), `test_acceptance_3d.py` (raw_response). Recompute + record all four at packet close.**
- tests/extract/test_acceptance_3d.py (A): b6ff2ef698fd8de501c8d0d49f37bb1582fce7dfe10c5512e456f081aae59771  *(pre-packet)*
- tests/extract/test_verify.py (A): 214a74866cfa4efeaa113cc0712ca4f72fcf66228581a4b6df9464080c300d7f  *(pre-packet)*
- tests/extract/test_ladder.py (A): 489418b99758a4e796e2484f264d9b3710b82fc0aecace89c9bc2104913b5d95  *(pre-packet)*
- extract/label_map_seed.json (A): b1c713616a661db5c036561466e0de6dc23d1cb0b71c80ab4b54176e0569255e
- tests/extract/test_verify_corpus.py (A): c79a13237e597e4a954099eae78419eb735bbc680e01d704dcd3bd1d73f9346b
- tests/extract/conftest.py v2 (A): 9a9e771e3078c247ae56bc8730070aed6c58ada3de913666315979f6ff56dd87
- tests/extract/test_verify_fix1.py (A): bb6aa81aee45dc83ba29c4ccc66fb9c568b696dd89f3f1686d7aedb118f3379f
- tests/extract/test_verify_fix2.py (A): 532cdb72e3742447f3b69d001cbb8906afbd3dd882a448d2c12095d3fa682aea
- tests/extract/test_extract.py (A): 434b147f2aaa09d3995cfcb5da660cf401e1bfbb6a162e30d5a73e6b2a92e521  *(pre-packet)*
- tests/retrieval/ground_truth.json (B): cfef42cd68ed861927c1bf200c7b0c2902796b49b20db735aa40355dfb411e38

## Validated results (evidence, not assumptions)
- Phases 0–2 stand. Full suite last green at **319/319** (pre-3D-fix, user clean terminal).
- **3a (Decision 47):** SOURCED-CORRECT upstream 1,756 (×3, both k), downstream 229 (×3); both traps FLAG under recovery; self-check reproduced shipped 3D-2 baseline.
- **Rule F (Decision 48):** GHG p123 both 19.4 and 19.20 → FLAG; regression scan over both live results DBs = **0 flips**; downstream_q1 229 stays a valid single-comparison pass; traps monotone-safe.
- **downstream_per_tonne (Decision 49):** honest locate miss — Gemma AND Qwen NOT_FOUND 8/8 on p5 though "$226" is printed; period not locally anchored. novelis (462) honest miss.
- **Projected gate after PACKET-3D-FIX:** 14/17 both k, 0 wrong, 2/2 traps, checks green. Re-run confirms.

## Projected pass/miss map (both k, after 3a + Rule F)
- **Recovered → PASS:** upstream_ebitda_per_tonne (1,756). **Stable → PASS:** downstream_ebitda_q1fy26 (229). **Plus the 12 already-passing.**
- **Correct FLAGS (the 3 misses):** ghg_intensity_fy26 (flattened table, no period binding); novelis_ebitda_per_tonne_fy26_ar (retrieved pages fail period; confirming page un-retrieved + Rule-F flag); downstream_ebitda_per_tonne_q4fy26 (locate miss — period not anchored to $226).
- **Traps:** both FLAG at both k.

## Open threads
1. **PACKET-3D-FIX** — the only remaining Phase-3 build. Implement 3a (extract.py) + Rule F (verify.py) + 1b `manual_refs` (extract.py/ladder.py/results schema) + `raw_response` in malfunction record (acceptance.py). Per-packet review; scope agent tests to the packet only (Decision 35). Then user re-runs 3D-2 → expect 14/17 both k, 0 wrong, 2/2 traps, checks green → Phase 3 closes.
2. **Locate-vs-verify period-anchoring asymmetry (NEW, Decision 49).** locate demands the period adjacent to the number; verify's ±300 window accepts it far away. On downstream_per_tonne locate is *correctly* stricter. Do not "fix" by relaxing locate or tightening verify inside Phase 3. Candidate future work: a period-proximity signal, or a locate prompt that passes the period more explicitly — firewall-touching, Phase 4+.
3. **Phase 5 parsing: `AR-FY26.pdf` p123 GHG table parses as ZERO tables** (flattened). This is what made the fabrication possible. Correct parsing would let table-mode confidently source 19.4 — still wrong vs GT 19.20 — so parsing alone is NOT a fix; the metric is genuinely ambiguous (table `#`-footnoted 19.4 vs narrative 19.20). Log for Phase 5 + revisit GHG ground truth then.
4. **Phase 4 re-run/upsert policy** (Decision 43) — production re-runs collide with `UNIQUE(company,segment,metric,period)`.
5. **Same-label cross-segment / segment attribution** — rides on label-map keying, explicit in Phase 4. (Confirmed NOT the cause of the downstream_per_tonne flag — that was a clean locate miss.)
6. Vocabulary duplication in `verify.py` (parse_value vs narrative pattern) — consolidate opportunistically; note the new `_is_clean_numeric` (3a) reuses parse_value + a letter-free check.
7. Investor-deck + BRSR parse quality — Phase 5. Re-run `diag_fix2_headers.py` after any parse change.
8. Seed provenance polish (optional).
9. **Gemma-12B A/B (parked, post-Phase-3).** Re-run acceptance with `--gemma gemma4:12b`, identical gate; watch for more `inconsistent` malfunctions and any trap breach. Keep separate from 3D-fix.

## Notion
Architecture section owes the whole 3D layer + this session: 3a recovery routing (Decision 47), Rule F narrative tightening + the flattened-table fabrication story (Decision 48), the 14/17 disposition + locate/verify asymmetry (Decision 49). **The strongest write-up is the narrative: "0 wrong values" in 3D-2 was partly the GHG malfunction masking a value the narrative gate would have sourced — the firewall thesis caught a live fabrication path one layer up.** Flag for the next documentation pass.
