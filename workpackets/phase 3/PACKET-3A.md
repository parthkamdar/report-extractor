# PACKET 3A — extract/verify.py (cell-context verify gate)

**Phase 3, packet 1 of 4. Per-packet review mode: implement this packet only, report, stop.**

## 0. Gate-proof (mandatory first step)
Run `pwd` and `python --version`. Paste observed output at the top of your report.
If commands do not execute, write BLOCKED.md and stop.

## 1. Objective
Implement the deterministic verification layer: given a candidate value (a string a
model claims to have found) and one page's content (text + parsed tables), decide
whether that value is verifiably printed in the expected cell context (row label +
column header) or narrative context (label proximity). Pure functions, zero LLM
calls, fully deterministic. This module is the project's fabrication firewall.

## 2. File layout (create exactly this; touch nothing else)
```
extract/__init__.py          # empty
extract/verify.py            # everything specified below
```
`tests/extract/test_verify.py` is provided by the architect. It is read-only.
`ingest/`, `retrieval/`, `tests/` (all of it), and `ground_truth.json` are sealed.

## 3. Interface contracts

All dataclasses frozen. Use `decimal.Decimal` for all numeric comparison — never
float equality. No mutation of inputs. Stdlib only (dataclasses, decimal, re,
json, typing).

```python
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Sequence

@dataclass(frozen=True)
class ParsedValue:
    magnitude: Decimal        # numeric value as printed, sign applied, scale NOT applied
    scale: Decimal            # multiplier from scale word: crore=10**7, lakh=10**5,
                              # thousand=10**3, million/mn=10**6, billion/bn=10**9; else 1
    has_scale_word: bool      # True iff an explicit scale word was present
    currency: str | None      # "INR" (₹, Rs, Rs., INR) | "USD" ($, USD) | None
    percent: bool             # True iff a % sign was attached
    raw: str                  # the original input string, untouched

def parse_value(raw: str) -> ParsedValue | None:
    """None if no parseable number. Handles: thousands commas (1,756), decimals,
    currency symbols/words before or after, scale words, %, parenthesized
    negatives ('(226)' -> -226), leading minus, surrounding whitespace, and a
    trailing unit tail after the number (e.g. '462 per tonne', '19.20 tCO2e/t')
    which is ignored for parsing purposes."""

def values_equivalent(a: str | ParsedValue, b: str | ParsedValue) -> bool:
    """Deterministic equality for a candidate vs printed text.
    Rules, in order:
    1. Either side unparseable -> False.
    2. Currencies BOTH present and different -> False. (Missing on one side is
       compatible — tables print bare numbers under a currency header.)
    3. Equal if magnitude*scale compares equal as Decimal, OR if exactly one
       side has a scale word and bare magnitudes compare equal (Decision 15:
       model says '₹229 crore', table cell prints '229' under a '₹ crore'
       header — these must match).
    4. Decimal comparison, so trailing zeros are insignificant: 19.20 == 19.2.
    5. percent flag mismatch alone does NOT fail (missing-unit compatibility,
       same reasoning as currency rule)."""

def normalize_label(s: str) -> str:
    """casefold, replace all punctuation with spaces, collapse whitespace,
    canonicalize ton->tonne (word-boundary: 'ton'/'tons' -> 'tonne';
    'tonne'/'tonnes' -> 'tonne'; do not touch words merely containing 'ton')."""

def labels_match(variant: str, label: str) -> bool:
    """True iff the normalized token set of `variant` is a subset of the
    normalized token set of `label`. So variant 'aluminium ghg intensity'
    matches label 'Aluminium-specific GHG intensity'; variant 'ebitda per
    tonne' does NOT match label 'Employee count'."""

@dataclass(frozen=True)
class Table:
    headers: list[str]        # column headers; headers[0] heads the row-label
                              # column and may be ''
    rows: list[list[str]]     # rows[i][0] is the row label; rows[i][j] aligns
                              # with headers[j]

def tables_from_json(table_json: str | None) -> list[Table]:
    """Adapter from the ingest `snippets.table_json` format (see ingest/parse.py
    for the writer — read it, do not modify it) to Table. None/empty/'[]' ->
    []. Ragged rows: pad with ''. This is the ONLY function that knows the
    stored format; everything downstream consumes Table."""

@dataclass(frozen=True)
class CellMatch:
    table_index: int
    row_index: int
    col_index: int            # >= 1 (data columns only)
    row_label: str            # verbatim rows[row_index][0]
    col_header: str           # verbatim headers[col_index]
    cell_text: str            # verbatim cell content

def find_in_tables(value: str, tables: Sequence[Table]) -> list[CellMatch]:
    """All data cells (col >= 1) where values_equivalent(value, cell). Scan
    order: table, then row, then column — deterministic."""

@dataclass(frozen=True)
class VerifySpec:
    value: str                            # candidate value string from the model
    row_label_variants: tuple[str, ...]   # at least one must match (labels_match)
    col_header_variants: tuple[str, ...]  # () = no period/segment requirement

@dataclass(frozen=True)
class VerifyResult:
    passed: bool
    mode: Literal["table", "narrative", "none"]
    source_string: str | None    # table: verbatim cell_text; narrative: the
                                 # verbatim context window (substring of page_text)
    matched_row_label: str | None
    matched_col_header: str | None
    fail_reason: str | None      # one of the exact strings in section 4, else None

NARRATIVE_CONTEXT_CHARS = 300    # module-level constant

def verify_cell(spec: VerifySpec, page_text: str, tables: Sequence[Table]) -> VerifyResult:
    """The gate. Semantics in section 4."""

def verify_snippet(spec: VerifySpec, page_text: str, table_json: str | None) -> VerifyResult:
    """Convenience: tables_from_json + verify_cell."""
```

## 4. verify_cell semantics (normative)

**Table mode (checked first, always preferred).** A cell PASSES iff:
- `values_equivalent(spec.value, cell_text)`, AND
- `labels_match(v, row_label)` for some `v` in `row_label_variants`, AND
- `col_header_variants == ()` OR `labels_match(h, col_header)` for some `h`.

First passing cell in scan order wins: `passed=True, mode="table"`,
`source_string=cell_text`, matched fields verbatim from the cell.

**Narrative mode (only if no table cell passes).** For each occurrence of a
token equivalent to `spec.value` in `page_text` (an occurrence = a maximal
number-token in the text, with adjacent currency symbol / scale word / %
absorbed, such that `values_equivalent` holds against it), take the window of
±`NARRATIVE_CONTEXT_CHARS` around it (clamped to page bounds). The occurrence
PASSES iff:
- some `row_label_variants` entry has all its normalized tokens present in the
  normalized window, AND
- `col_header_variants == ()` OR some entry likewise fully present in the window.

First passing occurrence (left to right): `passed=True, mode="narrative"`,
`source_string=` the verbatim window, `matched_col_header=None` unless a header
variant matched, in which case the variant string.

The second condition is load-bearing: when the caller supplies period/segment
header variants, a narrative sentence that states the value WITHOUT the period
must FAIL. This is the $1,756 period-ambiguous-bullet lesson (Decision 14).

**Failure.** `passed=False, mode="none", source_string=None`. `fail_reason` is
the first applicable of exactly:
1. `"value_not_on_page"` — no table cell and no narrative occurrence is
   values_equivalent to spec.value.
2. `"value_found_wrong_column"` — ≥1 table cell matched the value AND its row
   label matched a variant, but its column header matched no header variant.
3. `"value_found_wrong_row"` — ≥1 table cell matched the value, but none with a
   matching row label.
4. `"period_ambiguous"` — a narrative occurrence had a matching label variant
   in-window, but header variants were required and none was in-window.
5. `"label_not_near_value"` — narrative occurrence(s) exist but no label
   variant is fully in any window.

**Out of scope, permanently:** concept mismatch (the p120 CO₂e trap — a value
genuinely printed with a plausible-looking label for the wrong concept) is NOT
this gate's job and cannot be. Decision 9: confirm-once mapping (Phase 4) is the
only defense. Do not add heuristics for it.

## 5. Constraints
- Zero LLM calls, zero network, zero randomness, zero filesystem writes.
- Decimal arithmetic only for value comparison.
- No modification to any sealed path (section 2).
- Every `source_string` returned must be verbatim printed text: table mode — the
  exact cell string; narrative mode — an exact substring of `page_text`.
  Provenance is the point of this module.

## 6. Acceptance gate
```
pytest tests/extract/test_verify.py -q
```
All green, plus `pytest tests/retrieval -q` still 40/40 (proves no sealed-path
damage). Paste both outputs in your report. "Done" without pasted output is not
done.

## 7. Report format
1. Gate-proof output (section 0).
2. Files created (paths only).
3. Both pytest outputs, verbatim.
4. Any deviation from the contracts, with reason (deviations require architect
   sign-off — expect the packet to be revised rather than the tests).
