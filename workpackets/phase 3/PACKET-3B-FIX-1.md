# PACKET-3B-FIX-1 — two defects in `extract/extract.py`

Follow-up to PACKET-3B. The structure was accepted; two defects and three
minor items need fixing before commit.

Only `extract/extract.py` changes. Do not touch anything else.

---

## Before you start

Run `git rev-parse --short HEAD` and paste the output in your report.
If you cannot run commands, stop and write `BLOCKED.md`.

The test file `tests/extract/test_extract.py` has been updated by the architect
(53 test functions, 63 collected). **Do not modify it.** If a test looks wrong,
stop and write `BLOCKED.md`.

---

## F1 — blank value on a not-found claim (defect)

Current code:

```python
if value is not None:
    return ... "inconsistent: found is false but value is not null"
```

A model can legally return `{"found": false, "value": "", ...}` — the schema
allows a string, and grammar-constrained models often emit `""` instead of
`null`. Today that becomes `ERROR`. It must be `NOT_FOUND`.

This matters because 3C escalates on `NOT_FOUND`. If refusals come back as
errors, the ladder never fires.

There is also an inconsistency inside the function: on `found=true`, a blank
value counts as *no value*; on `found=false`, a blank value counts as *a value*.
Blank must mean the same thing on both branches.

**Fix:** normalise blank to `None` before the found/not-found branch. Something
like:

```python
def _clean(v: str | None) -> str | None:
    if v is None:
        return None
    s = v.strip()
    return s or None
```

Apply it to `value`, `printed_label` and `source_string`, then branch.

---

## F2 — wrong error prefix for a missing `message` key (defect)

Current code returns `"inconsistent: response missing 'message' object"`.

`inconsistent:` means one thing only: the model contradicted itself about a
number. A missing `message` key is a malformed HTTP response. Two unrelated
failures must not share a prefix, because 3C reads these prefixes.

**Fix:** use `schema_violation:` for a missing `message` key, and for a
`message` that is not an object. Keep `empty_content:` for the case where
`message` exists but its content is empty — those stay distinct.

---

## Minor items — fix in the same pass

**M1. Parse `content`, not `raw_response`.**

```python
data = json.loads(raw_response)   # currently
data = json.loads(content)        # required
```

These are equal today only because of how `raw_response` was assigned 30 lines
earlier. If that precedence ever changes, this silently starts parsing the
model's *thinking* text as if it were the answer. Behaviour-neutral today and
not directly testable — make the change anyway.

**M2. Strip `printed_label` and `source_string`.** Currently only `value` is
stripped. These two feed the Phase 4 label map, so trailing whitespace would
ride along. `_clean` from F1 handles this.

**M3. Keep the response body on a non-200.** Currently `raw_response=""` is
returned, discarding e.g. `{"error": "model runner crashed"}`. Put the
serialised body into `raw_response`.

---

## Optional cleanup

The function has ~14 near-identical `return LocateResult(...)` blocks. A small
private helper that fills in the echo fields, model, timing and defaults would
cut it substantially. Optional — no behaviour change, and only if the full suite
stays green.

---

## Gate

Run the **full** suite at real paths. Not just the extract tests — the last
report ran 58 tests, which would not have caught damage anywhere else:

```
PYTHONPATH=. .venv/bin/pytest \
  tests/test_store.py tests/test_parse.py tests/test_ingest_integration.py \
  tests/extract tests/retrieval
```

Expected: **254 passed** (191 existing + 63 new). Runtime ~29 min.

## Report must contain

1. Output of `git rev-parse --short HEAD` from the start.
2. Full suite output, pasted, at the paths above.
3. `git status --porcelain`.
4. All six sacred-file hashes, computed with:
   `sed -e 's/[[:space:]]*$//' FILE | sha256sum`
   Expected for `tests/extract/test_extract.py`:
   `434b147f2aaa09d3995cfcb5da660cf401e1bfbb6a162e30d5a73e6b2a92e521`
5. `git diff` attached as a file, not summarised.
