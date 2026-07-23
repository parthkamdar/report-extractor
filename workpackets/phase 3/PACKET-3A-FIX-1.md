# PACKET 3A-FIX-1 — extract/verify.py: sign adjacency + table compaction

**Phase 3, corrective packet. Per-packet review mode: implement, report, stop.
All `.agents/rules/` apply, including: never modify gate artifacts to pass a
gate; any action outside this packet is a reportable deviation.**

## 0. Gate-proof (mandatory first step)
Run `pwd` and `.venv/bin/pytest tests/extract/test_verify.py -q` (must be 36
passed BEFORE you change anything — paste it). If not, BLOCKED.md and stop.

## 1. Why (evidence, measured on the real corpus)
1. **Sign absorption defect:** page layouts glue hyphens to labels
   (`Copper (tCO2e/MT)- 2.18`). The narrative occurrence pattern absorbs that
   hyphen as a minus, parses −2.18, and reports `value_not_on_page` for a
   value verifiably printed. Measured on AR p282 (2.18, 19.40).
2. **Column misalignment in real tables:** pdfplumber emits (a) offset tables
   — labels in col 0, every value one column left of its header (ER Novelis /
   Copper tables), and (b) intra-table misalignment — single cells under
   empty headers (ER consolidated highlights, EPS rows). Exact-position
   matching returns `value_found_wrong_column` for correct values. Measured
   on ER-May26 p3/p4/p5 and ER-Aug25 p3.

Both currently fail CLOSED (safe direction), but they false-flag values the
Phase 3 acceptance run must verify ($544, $8,673-class cells). The fixes below
were prototyped offline against the full ER + AR dump set: every acceptance-
critical value passes, every wrong-quarter trap still fails, and the sparse-row
fabrication guard holds (Decision 23 discharge — the prototype results are
pinned in the new test file).

## 2. File layout
Modify `extract/verify.py` ONLY. Everything else is sealed, including all of
`tests/` (which now contains architect-provided `test_verify_fix1.py` and an
updated `conftest.py`).

## 3. Contract amendments (normative — supersede packet 3A where they overlap)

### 3.1 Narrative occurrence sign rule
In the narrative occurrence pattern, a `+` or `-` is part of the number IFF:
- it is IMMEDIATELY followed by a digit (no whitespace between sign and
  digits), AND
- the character before it is start-of-text, whitespace, `(`, `₹`, or `$`.

A hyphen glued to preceding text (`)- 2.18`, `Sales- 907`) or separated from
the digits (`- 19.40`) is a separator, not a sign. En dashes (`–`) and other
dash variants are NEVER signs. Parenthesized negatives are unchanged.
`parse_value` itself is already adjacency-safe and must not change behavior
for any input in the existing test suite.

### 3.2 find_in_tables: compaction with an arity guard
For each row, the candidate (col_header, cell) pairs are, in this order:
1. **Exact-position pairs** (unchanged): for c in 1..len(row)-1,
   (headers[c] or '', row[c]).
2. **Compacted pairs**, added ONLY when the arity guard holds:
   let H = [(j, headers[j]) for non-empty-after-strip headers[j]],
   R = [(c, row[c]) for non-empty-after-strip row[c]].
   Guard: len(R) == len(H) AND len(H) > 1.
   If it holds, zip R to H positionally; each zipped (c, cell)↔(j, hdr) with
   c >= 1 yields the pair (hdr, cell) carrying ORIGINAL col_index = c.
Deduplicate identical (col_index, col_header, cell_text) triples; scan order
within a row: exact pairs ascending c, then compacted pairs ascending c.
CellMatch fields are unchanged; `cell_text` and `col_header` remain verbatim
strings from the stored table.

**Rationale for the guard (do not weaken it):** a row with a genuinely
missing value compacts SHORTER than the header — re-pairing it would shift
every subsequent value onto the wrong period, which is fabrication. When the
guard fails, exact position only; the gate fails closed.

### 3.3 Everything else
All other 3A semantics unchanged: table-over-narrative preference, failure
taxonomy and precedence, NARRATIVE_CONTEXT_CHARS, Decimal-only comparison,
verbatim provenance, zero LLM / network / randomness / writes.

## 4. Acceptance gate (all four, paste all outputs verbatim)
```
.venv/bin/pytest tests/extract/test_verify.py -q         # 36 passed (regression)
.venv/bin/pytest tests/extract/test_verify_corpus.py -q  # 12 passed (regression)
.venv/bin/pytest tests/extract/test_verify_fix1.py -q    # 16 passed (the fix)
.venv/bin/pytest tests/retrieval -q                      # 40 passed (sealed intact)
```
"Done" without all four pasted outputs is not done.

## 5. Report format
1. Gate-proof (section 0, including the pre-change 36-passed run).
2. Diff summary of extract/verify.py in your own words (what changed, where).
3. All four pytest outputs, verbatim.
4. Deviations: every command outside sections 0/4 and the verify.py edit, or
   "none". Deviations require architect sign-off.
