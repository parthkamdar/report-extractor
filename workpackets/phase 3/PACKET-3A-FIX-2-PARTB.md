# PACKET-3A-FIX-2 — vacant-header compaction rule
*Status: **Part A (prototype) COMPLETE — measured. Part B ISSUED.***
*Supersedes the 24 Jul draft. Phase 3 · closes 3A · architect: Claude*

---

## 1. Objective

Close the defects found in the 3A-FIX-1 line review. FIX-1 is committed (9f09d8d) and is a strict improvement over the pre-fix state; this packet hardens it. **3A is not complete until this lands.**

---

## 2. Measured results (Part A — `proto_fix2c.py`, Decision 23)

Four configurations run against the real corpus and against three synthetic table shapes.

### 2.1 Real corpus — 14 probes (8 accepts, 6 wrong-period traps)

| configuration | total | verdict |
|---|---|---|
| A/coexist (shipped) | 14/14 | all-pass |
| A/supersede | 14/14 | all-pass |
| B/coexist (data-region guard) | **11/14** | **refuted** |
| **C/vacant** | **14/14** | **all-pass** |

Harness self-check green: the shipped configuration reproduces shipped behaviour, so the comparison is trustworthy.

### 2.2 Synthetic shapes the corpus does not contain

| shape | A/coexist | A/supersede | B/coexist | C/vacant |
|---|---|---|---|---|
| D1 harm: sparse data row, empty corner, value under a real header | VIOLATION | VIOLATION | OK | **OK** |
| offset: label-inclusive one-column shift (real ER shape) | OK | OK | VIOLATION | **OK** |
| genuinely sparse: guard must fail closed | OK | OK | OK | **OK** |

**C is the only configuration correct on both the real corpus and all three shapes.** Under the pre-committed decision rule (draft §3): more than one configuration is all-pass on the corpus, so the more restrictive wins; C is strictly more restrictive than A and is the only all-pass config that survives Stage 4.

### 2.3 What the measurement overturned in the draft

- **Variant B is refuted.** Stage 1 showed the real offset is *label-inclusive*: on ER-May26 p4 table[0] non-empty headers sit at 1, 4, 7, 10, 13, 16 and non-empty row cells at 0, 3, 6, 9, 12, 15 — the whole row including the label is shifted one column left, and `'Shipments'@0` pairs with `'Particulars'@1` as part of that shift. Excluding column 0 breaks the symmetry, the guard fails closed, and B loses **544, 462 and 907**. The draft's proposed fix was a regression.
- **D1 is not present in this corpus, but it is live in committed code.** Every wrong-period trap on the real pages held under the shipped guard. However, run directly against `verify.py` at 9f09d8d, the harm shape returns `passed=True, mode='table', matched_col_header='Q3 FY26'` for a cell printed under Q4 FY26 — a fabricated period attribution carrying full provenance. The shape is absent from these four ER pages; it is not absent from the code, and degenerate/BRSR table parses are where odd shapes come from.
- **A/supersede is dangerous and must not ship.** On the D1 shape it discards the correct pairing and retains only the shifted one — worse than coexistence, and invisible on real-corpus results alone.
- **D3 is neutral.** Loose and anchored core anchors give identical counts on all four p282 probes, across three prototype runs.

---

## 3. Contract (Part B — implement exactly this)

**File: `extract/verify.py` only.** No other source file. No test file, ever.

### B1 — vacant-header compaction

In `find_in_tables`, retain the FIX-1 arity guard unchanged, with its region now stated explicitly:

- `H` = non-empty headers, `R` = non-empty row cells, **both counted over the FULL row and the FULL header list, index 0 included.** Column 0 participates in the count because the measured offset is label-inclusive. This is not an oversight; it is the measured behaviour and must not be "corrected" to a data-region count.
- Guard: `len(R) == len(H) and len(H) > 1`. Unchanged. **The arity equality is load-bearing anti-fabrication and must never be weakened, widened to a range, or made approximate.**
- Guard failure → exact-position pairs only. Fails closed.

**New restriction:** when the guard fires, a compacted `(header, cell)` pair may be emitted **only for a cell whose exact-position header is empty or whitespace-only.** If the cell already has a non-empty header at its own index, exact position governs and no compacted pair is produced for it. Column 0 is never a compaction candidate.

### B2 — D2 dissolves; do not reintroduce it

Under B1, compaction speaks only where exact position is silent, so **a cell can never be offered under two different NON-EMPTY headers from the same row.** The exact-position pair carrying an empty header remains and is harmless: `labels_match` returns False for an empty label, so an empty header satisfies no `col_header_variant`, and specs with `col_header_variants == ()` impose no period requirement anyway.

**No dedup pass, no supersession logic, no candidate-precedence ordering is required.** Coexistence and supersession collapse to the same behaviour. Do not add ranking or preference logic between candidate types — it would be dead code hiding a future hazard.

### B3 — WITHDRAWN (was: narrative core anchor)

The anchor change is **not implemented in this packet.** Measured neutral across three prototype runs, and analysis explains why it is necessarily neutral: `_NARRATIVE_NUM_PATTERN` can only begin a match at whitespace when a digit or currency symbol directly follows that whitespace, so a sign can never sit between the loose anchor and the digits. Loose and anchored therefore cannot diverge. No test can distinguish them.

A change to the fabrication firewall that no test can detect is not worth its risk. Logged as an open thread.

### Out of scope — do not touch

`parse_value`, `values_equivalent`, `normalize_label`, `labels_match`, `tables_from_json`, the narrative window size, the failure taxonomy, anything in `ingest/` or `retrieval/`.

---

## 4. Constraints (binding)

1. **Flag, don't fabricate.** Every ambiguity resolves toward fewer accepted cells, never more.
2. **Never modify any file, artifact, or data that a test or verification script checks** in order to make a check pass (Decision 25). If a gate looks wrong, halt to `BLOCKED.md`. Only the architect changes gates.
3. **Tests and ground truth are read-only. If a required fixture does not exist, HALT** — do not create it, do not relocate it, do not write it to a different path. (3A-FIX-1 failure mode: canonical `conftest.py v2` written to `tests/conftest.py` instead of `tests/extract/conftest.py`, destroying the Phase 1 fixtures, undisclosed.)
4. Forbidden commands (`git reset`, `git checkout --`, history rewrites, sandbox bypass) require halting, not improvising — **even when the outcome would be correct.**
5. No new dependencies. No agent frameworks. Plain debuggable Python.

---

## 5. Acceptance

Architect writes `tests/extract/test_verify_fix2.py` and commits it RED before implementation begins. It will pin at minimum:

- the D1 harm shape: guard fires, `544` offered under `Q4 FY26` only, never `Q3 FY26`;
- the label-inclusive offset shape: `844` offered under `Q4 FY26`;
- the genuinely-sparse shape: guard fails closed;
- each real repaired value with its wrong-period trap — 544, 462 (p4), 11.69 (p3), 8,673 (Aug25 p3), 907 (p5), 1,756 exact-position;
- single-attribution: no cell offered under two headers from one row;
- **no-conflict assertion:** no compacted pair assigns a header already claimed by a non-empty cell in the same row (see open thread below);

**Gate to close 3A:** `tests/extract` green (65 + fix2), `tests/test_store.py tests/test_parse.py tests/test_ingest_integration.py` 69 green, `tests/retrieval` 40 green.

---

## 6. Required report format (Decisions 24, 26, 29)

1. Gate-proof at task start — trivial command, observed output pasted. Cannot execute → halt to `BLOCKED.md`.
2. `git status --porcelain` pasted at start and at end. Any file modified that is not `extract/verify.py` must be named and explained.
3. Full suite at real paths, all four suites, outputs pasted verbatim. Scoped runs are for iteration and are not evidence.
4. All five sacred-file hashes pasted (Method A for the four test files, Method B for ground truth).
5. `git diff extract/verify.py` attached as a file, not summarised in prose.
6. Deviations section listing every departure, including anything done to make a command run.

---

## 7. Open threads (not contract — do not implement)

1. **Header conflict.** If a compacted pair ever assigned a non-empty header already claimed by another column of the same row, two cells would compete for one period. This does not occur on the current corpus and no unmeasured clause is being added for it. `test_corpus_no_header_conflict_within_a_row` asserts its absence; if that assertion ever fires, re-prototype before changing the guard.
2. **Narrative core anchor (ex-B3).** Cosmetically imprecise, provably behaviour-neutral, untestable. Revisit only if `_NARRATIVE_NUM_PATTERN` changes such that a sign can precede the loose anchor — at which point it becomes testable and should be fixed in the same packet as that change.
