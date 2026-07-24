# PACKET-3A-FIX-2 — arity guard region + candidate supersession
*Status: **DRAFT — Part A (prototype) must run and be reviewed before Part B is issued to any agent.** Decision 23 binds: no scoring/pairing change enters `extract/verify.py` before an offline prototype has measured it against the real corpus.*

*Phase 3 · closes 3A · architect: Claude · issued: 24 Jul 2026*

---

## 1. Objective

Close the three defects found in the 3A-FIX-1 line review. Two of them are live anti-fabrication holes in the verify gate; one is a latent imprecision. FIX-1 itself is committed (9f09d8d) and is a strict improvement over the pre-fix state — this packet hardens it, it does not revert it.

**3A is not complete until this packet lands.**

---

## 2. The defects

### D1 — the arity guard counts column 0 (SEVERITY: high)

Decision 28(b) says compaction fires "ONLY under the arity guard (non-empty counts equal, >1)". It does **not** say over which region the counts are taken. The implementation counts over the whole row and the whole header list, which is the literal reading of my contract — **this is an architect specification defect, not an agent deviation.**

Consequence: the row label and the corner header participate in the count, so a **sparse data row** can pass the guard whenever the label/corner asymmetry compensates for the missing cell. Demonstrated:

```
headers = ["", "Q4FY26", "Q3FY26", "FY26"]
row     = ["Novelis EBITDA/t", "544", "", "462"]

variant A (current — whole row / whole header list):  guard_fired=True
    (1, 'Q4FY26', '544')      <- correct, exact position
    (2, 'Q3FY26', '')
    (3, 'FY26',   '462')
    (1, 'Q3FY26', '544')      <- COMPACTED: 544 now also offered as Q3FY26

variant B (data region — row[1:] / headers[1:]):      guard_fired=False
    (1, 'Q4FY26', '544')
    (2, 'Q3FY26', '')
    (3, 'FY26',   '462')
```

Under variant A, `544` is offered under **both** its correct quarter and the wrong one. A wrong-quarter trap asking "is 544 the Q3FY26 figure?" finds a table candidate saying yes. This is precisely the period shift Decision 28's rationale names as the fabrication direction, and it is exactly the case `test_sparse_row_arity_guard_blocks_repairing` does not cover.

Variant B fails closed on the same input.

**Open question for measurement:** variant B may also *enable* repairs that variant A currently misses. On a synthetic offset layout with an empty corner header, A's guard does not fire (R exceeds H) while B's does and pairs correctly. Since the measured Novelis/Copper offset repairs *do* currently fire under A, those real tables must have a non-empty corner header. Part A confirms or refutes that.

### D2 — compacted pairs coexist with exact-position pairs (SEVERITY: high)

Dedup is by `(col_idx, header, cell)` triple, so a compacted pair with a shifted header is a **new** candidate rather than a correction. One physical cell is then offered under two headers, giving the verifier two chances to say yes. The demonstration above is D1 and D2 compounding: the guard fires when it shouldn't, *and* the bad pairing is added instead of replacing.

Decision 28's intent is repair, not ambiguity. Candidate semantics should be: when the guard fires, compacted pairs **supersede** exact-position pairs for the columns they cover.

### D3 — sign-absorption core anchor can land on whitespace (SEVERITY: low)

`re.search(r'(?:currency)?\s*\d', matched_str)` can match starting at the whitespace, so `core_start_in_page` points at a space, `page_text[core].isdigit()` is False, and absorption silently no-ops. On the measured `'MT)- 2.18'` case the outcome is correct by accident. Anchor to the first digit-or-currency character.

### Not defects — confirmed correct, do not change

- Dash variants (en-dash, em-dash, U+2212) can never be signs: the pattern no longer contains `[+-]` and the whitelist is ASCII-only. Contract satisfied. Accepted consequence: a typographic minus `−2.18` reads positive, which is the contract.
- The sign whitelist `start | whitespace | ( | ₹ | $`, correctly excluding `)`. This is what kills the p282 defect.
- Guard threshold `len(H) > 1`.

---

## 3. Part A — prototype (architect-owned, user-run)

**Deliverable:** `proto_fix2.py` at repo root (gitignored, alongside `verify_3a_close.sh`).

It reimplements the pairing and sign logic standalone and imports only `values_equivalent` from `extract.verify`. It changes nothing, is never imported by `extract/`, and does not touch `tests/`.

```bash
PYTHONPATH=. .venv/bin/python proto_fix2.py
```

It reports, for every acceptance-critical value and every trap on ER-May26 p3/p4/p5, ER-Aug25 p3 and AR p282, which column headers the value is offered under in each of four configurations:

| | coexist (current) | supersede |
|---|---|---|
| **variant A** — whole row / whole headers (current) | `A/coexist` = shipped behaviour | |
| **variant B** — data region only | | |

plus a D3 section checking that the anchored core is behaviour-neutral on the p282 probes.

**Report back:** the full stdout. Nothing else is needed.

### Decision rule — pre-committed before seeing the data

Stated now so the measurement cannot be rationalised after the fact:

1. The chosen configuration must be **all-pass**: every accept probe offered under its expected header, every trap probe *not* offered under its trapped header. If more than one configuration is all-pass, choose the more restrictive (B before A; supersede before coexist).
2. If `B/supersede` is all-pass → it becomes the contract. This is the expected outcome.
3. If B causes an accept probe to be *lost* (guard now fails closed on a table it used to repair), B is still preferred and the lost value is handled by widening the guard's definition of "region", **never** by loosening the arity equality. Report it and I will re-spec.
4. If any configuration lets a trap through, that configuration is dead regardless of how many accepts it wins.
5. If D3's anchored variant diverges from loose on any probe, the anchor change is deferred to its own packet — something is load-bearing that I have not understood.

---

## 4. Part B — implementation contract (issued only after Part A)

Written here in final form so the shape is visible, but **not to be handed to an agent until Part A's output is reviewed**. Values in `<angle brackets>` are fixed by measurement.

**File:** `extract/verify.py` only. No other source file. No test file, ever.

**B1 — arity guard region.** In `find_in_tables`, the non-empty counts `H` and `R` are computed over the **data region only**: headers from index 1, row cells from index 1. Column 0 (row label / corner header) never participates in the count and is never a compaction candidate. Guard remains `len(R) == len(H) and len(H) > 1`; failure yields exact-position candidates only. **The arity equality is load-bearing anti-fabrication and must never be weakened, widened to a range, or made approximate.**

**B2 — supersession.** When the guard fires, compacted pairs replace exact-position pairs for the columns they cover; uncovered columns keep their exact-position pairs. A cell is never offered under two different headers from the same row.

**B3 — core anchor.** The sign-absorption core is located at the first digit-or-currency character of the match, not via an expression whose leading `\s*` can consume the anchor. All other sign rules from Decision 28(a) unchanged.

**Out of scope — do not touch:** `parse_value`, `values_equivalent`, `normalize_label`, `labels_match`, `tables_from_json`, the narrative window size, the failure taxonomy, anything in `ingest/` or `retrieval/`.

---

## 5. Constraints (binding on the implementing agent)

1. **Flag, don't fabricate.** Every ambiguity resolves toward fewer accepted cells, never more.
2. **Never modify any file, artifact, or data that a test or verification script checks** in order to make a check pass (Decision 25). If a gate looks wrong, halt to `BLOCKED.md`. Only the architect changes gates.
3. **Tests and ground truth are read-only.** If a required fixture does not exist, **halt** — do not create it, do not relocate it, do not write it to a different path. (This is the 3A-FIX-1 failure mode: canonical `conftest.py v2` was written to `tests/conftest.py` instead of `tests/extract/conftest.py`, destroying the Phase 1 fixtures. The content was right; the path was wrong; it was not disclosed.)
4. Forbidden commands (`git reset`, `git checkout --`, history rewrites, sandbox bypass) require halting, not improvising — **even when the outcome would be correct**.
5. No new dependencies. No agent frameworks. Plain debuggable Python.

---

## 6. Acceptance

Architect writes `tests/extract/test_verify_fix2.py` after Part A and commits it RED before the agent starts. It will pin, at minimum:

- the D1 counter-example above, asserting the guard does **not** fire and `544` is offered only under Q4FY26;
- one test per real repaired value confirmed by Part A, each with its wrong-quarter trap;
- a supersession test: a cell covered by compaction is offered under exactly one header;
- D3 neutrality on the p282 probes.

**Gate to close 3A:** `tests/extract` all green (65 + the new fix2 tests), `tests/test_store.py tests/test_parse.py tests/test_ingest_integration.py` 69 green, `tests/retrieval` 40 green.

---

## 7. Required report format (Decisions 24, 26, 29)

1. **Gate-proof at task start** — run a trivial command, paste observed output. If commands cannot be executed, halt to `BLOCKED.md` immediately.
2. **`git status --porcelain` pasted at start and at end.** Any file modified that is not `extract/verify.py` must be named and explained.
3. **Full suite run at real paths**, all four suites, outputs pasted verbatim. Scoped runs are for iteration only and are not evidence.
4. **Sacred-file hashes pasted** (Method A for the four test files, Method B for ground truth) — see PROJECT_STATE.
5. **`git diff extract/verify.py` attached as a file**, not summarised in prose.
6. **Deviations section** listing every departure from this packet, including anything done to make a command run.
