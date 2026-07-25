# PACKET-3C-FIX-2 — the period always constrains the column

## Objective
Close two defects found at the 3D pre-flight review (Decisions 41–42):

- **Break 1 (false failure):** `fallback_variants` emits the whole period string as the
  single column variant. "FY26 (full year)" can never match a printed header ("FY26"),
  so every full-year question fails on vocabulary, not correctness.
- **Break 2 (wrong-period acceptance):** table-mode column matching is token-subset
  (`labels_match`), so variant "FY26" ⊆ header "Q4 FY26" — a full-year question can
  source a quarter cell. A superset header is a **different period**, not decoration.
- **Ladder gap:** on a label-map hit, seed `col_header_variants` flow into `VerifySpec`
  verbatim. Seed entries carry `[]`, and empty cols mean "any column passes" — the
  curated path is *weaker* than fallback. The period must constrain every path.

## Files
- **Modify:** `extract/verify.py` (Decision 41 — sealed 3A file, reopened on Break-2
  evidence), `extract/ladder.py` (Decision 42).
- **Replace verbatim (ARCHITECT-AUTHORED, do not edit):**
  `tests/extract/test_verify.py` (40 tests), `tests/extract/test_ladder.py` (39 tests).
  Install exactly as supplied; verify hashes (below) before running anything.

## Change 1 — extract/verify.py
Add a public function (near `labels_match`):

```python
def headers_match(variant: str, header: str) -> bool:
    """Column matching is normalized EQUALITY, not token-subset (Decision 41).

    A header that is a superset of the variant ('Q4 FY26' vs 'FY26') denotes a
    DIFFERENT period, unlike row labels where extra tokens are decoration.
    Normalization still strips punctuation/footnote marks ('FY26*' == 'FY26').
    """
    v = normalize_label(variant)
    if not v:
        return False
    return v == normalize_label(header)
```

In `verify_cell`, **table mode only**, change the column check from `labels_match`
to `headers_match`:

```python
col_ok = (spec.col_header_variants == ()) or any(
    headers_match(h, match.col_header) for h in spec.col_header_variants
)
```

**Change nothing else in verify.py.** Row matching stays `labels_match` (subset).
Narrative mode stays exactly as is: col tokens as a subset of the window — this is a
documented residual, pinned by `test_verify_narrative_col_tokens_remain_subset`.
Empty-cols semantics (`()` = no column constraint) are unchanged.

## Change 2 — extract/ladder.py
Add a public function:

```python
_PAREN = re.compile(r"\([^)]*\)")

def period_variants(period: str) -> tuple[str, ...]:
    """Column variants derived from a question period (Decision 42).

    Strips parenthetical qualifiers: 'FY26 (full year)' -> ('FY26',).
    Periods without parentheticals pass through: 'Q1 FY26' -> ('Q1 FY26',).
    """
    base = " ".join(_PAREN.sub(" ", period).split())
    return (base,) if base else (period,)
```

Route `fallback_variants` through it:

```python
def fallback_variants(metric: str, period: str) -> LabelVariants:
    return LabelVariants((metric,), period_variants(period))
```

In `resolve_cell`, compose column variants uniformly on BOTH the hit and miss paths —
the period always constrains; seed cols are additive alternates, never a replacement:

```python
variants = lookup_variants(conn, request.company, request.segment, request.metric)
if variants is None:
    variants = fallback_variants(request.metric, request.period)

base_cols = period_variants(request.period)
extra_cols = tuple(c for c in variants.col_header_variants if c not in base_cols)
col_vars = base_cols + extra_cols

def spec_for(val: str) -> VerifySpec:
    return VerifySpec(
        value=val,
        row_label_variants=variants.row_label_variants,
        col_header_variants=col_vars,
    )
```

Assume `request.period` is non-empty (true for all ground-truth cells); do not add
speculative handling. Change nothing else in ladder.py.

## Constraints (standing rules apply)
- Sacred/test files: install the two supplied files **verbatim**; never edit them or
  any other file under `tests/`. If any test looks wrong, write `BLOCKED.md` and stop.
- **Scoped run only:** `python -m pytest tests/extract -q`. NEVER run the full suite
  or the top-level ingest tests (`tests/test_*.py`) — Decision 35; they crash this
  machine under Antigravity. Full-suite verification is the user's job afterwards.
- If any test **outside the two replaced files** fails after the change (candidates:
  `test_verify_corpus.py`, `test_verify_fix1.py`, `test_verify_fix2.py`), do NOT fix
  or adjust anything — write `BLOCKED.md` naming the failing tests and stop.
- No agent frameworks; no changes to `ingest/`, `retrieval/`, `extract/extract.py`,
  `extract/client.py`, or the pinned seed `extract/label_map_seed.json`.

## Acceptance
1. `python -m pytest tests/extract -q` → **189 passed** (64 extract + 40 verify +
   12 corpus + 17 fix1 + 17 fix2 + 39 ladder), zero failures/errors/skips.
2. Report the Method A hash (`sed -e 's/[[:space:]]*$//' FILE | sha256sum`) of both
   installed test files; they must equal the architect's pins:
   - `tests/extract/test_verify.py`: `214a74866cfa4efeaa113cc0712ca4f72fcf66228581a4b6df9464080c300d7f`
   - `tests/extract/test_ladder.py`: `489418b99758a4e796e2484f264d9b3710b82fc0aecace89c9bc2104913b5d95`
3. Report Method A hashes of the untouched sacred set (corpus, fix1, fix2, extract,
   conftest, ground_truth Method B) for drift check against PROJECT_STATE.md.
4. Deliver: `git status --porcelain` + full `git diff` of `extract/verify.py` and
   `extract/ladder.py`. No other file may appear in the diff besides the two
   installed test files.
