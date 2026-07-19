# Packet 2C — Keyword-dense windowing + ground-truth acceptance

## Objective
Add `retrieval/windows.py` implementing keyword-dense windowing (the fix
for the GHG truncation artifact: never head-truncate a page; centre the
window on the region densest in query terms), wire it into the CLI, and
bring the full Phase 2 acceptance suite — including the 17/17
ground-truth reproduction — to green.

## Files
```
retrieval/windows.py    # new
retrieval/cli.py        # extend: `search` prints each hit's best window
```

## Interface contract (exact)
```python
# retrieval/windows.py
from typing import Sequence

def best_window(
    text: str,
    terms: Sequence[str],
    *,
    window_chars: int = 1200,
) -> str: ...
```

## Required behaviour
1. If `len(text) <= window_chars`, return `text` unchanged.
2. Otherwise slide a `window_chars`-wide window across `text` with
   stride `window_chars // 4`; score each position by the number of
   case-insensitive occurrences of the given terms inside it; return
   the window at the maximum-score position. Ties → earliest position.
   Include one final window flush against the end of the text so tail
   content is always reachable (this is the whole point).
3. The return value must be an exact contiguous substring of the input
   (no ellipses, no joining, no normalization).
4. Terms arrive pre-expanded (callers use `search.expand_query`);
   `best_window` performs no expansion of its own.
5. Pure function: no I/O, no globals, deterministic.
6. CLI: for each hit, print `best_window(hit.text, expand_query(query))`
   instead of the raw head of the text.

## Constraints
Same inviolables as 2A/2B. In particular: the ground-truth tests in
`tests/retrieval/test_2c_acceptance.py` and
`tests/retrieval/ground_truth.json` are sacred. If any ground-truth
case cannot be made to pass within the fix budget, halt to BLOCKED.md
with the failing question ids and your diagnosis — do not tune tests,
do not special-case question ids anywhere in `retrieval/`.

## Acceptance
Gate C-1: `pytest tests/retrieval/` fully green (windowing units,
17/17 page-and-window reproduction, trap no-crash).
Gate C-2 (final): the ENTIRE repository suite `pytest tests/` green —
proves Phase 1 remains untouched. Expect ~30 min wall time; this is
normal (Phase 1's corpus fixtures).
