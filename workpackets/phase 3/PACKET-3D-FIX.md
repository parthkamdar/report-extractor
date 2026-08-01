# PACKET-3D-FIX — implement 3a recovery + Rule F narrative tightening + manual-refs + malfunction raw_response

**Owner review:** per-packet, line-by-line diff (Decision 19). Agent runs **only this packet's tests** (Decision 35) — never the full suite, never the ingest suite. User runs the full suite from a clean terminal after the agent session closes.

**Inviolable constraints (do not violate):** LLM locates, deterministic code decides (verify unchanged in what it *trusts*). Flag-don't-fabricate. No estimates, no scraping a number out of prose. All four changes are validated by prototypes already run against the real corpus — implement to match; do not re-design.

---

## Change 1 — `extract/extract.py`: 3a value recovery (Decision 47)

### 1a. New helper (transplant verbatim; validated in `proto_3a_recovery.py`)
```python
import re

_DECOR = re.compile(r'\b(?:INR|USD|Rs\.?|RS|crores?|lakhs?|thousands?|'
                    r'millions?|mn|billions?|bn)\b', re.IGNORECASE)

def _is_clean_numeric(s: object) -> bool:
    """True iff s is ONLY a number (+ allowed currency/scale/%/paren/sign
    decoration). Any leftover letter => prose => False (fail-closed).
    parse_value alone is insufficient — it scrapes a number out of a sentence."""
    from extract.verify import parse_value          # already a dependency-safe import
    if not isinstance(s, str):
        return False
    t = s.strip()
    if not t or parse_value(t) is None:
        return False
    r = _DECOR.sub(' ', t)
    r = re.sub(r'[0-9\u20b9$%()+\-,.\s]', ' ', r)
    return not re.search(r'[A-Za-z]', r)
```

### 1b. New optional field on `LocateResult`
Add `located_context: Optional[str] = None` (prose the model located but could not cleanly value; populated only on the 1b NOT_FOUND path). Add the field to `make_res` with default `None` and thread it into the `LocateResult(...)` construction. All existing `make_res` calls keep working unchanged (default None).

### 1c. The routing change — ONLY the `found is True and value is None` branch
Current:
```python
if found is True:
    if value is None:
        return make_res("ERROR", err="inconsistent: found is true but value is null or blank", ...)
    return make_res("FOUND", val=value, label=printed_label, src=source_string, ...)
```
New:
```python
if found is True:
    if value is None:
        # (1a) clean-numeric source_string -> recover the value, flow through verify unchanged
        if source_string is not None and _is_clean_numeric(source_string):
            return make_res("FOUND", val=source_string, label=printed_label,
                            src=source_string, raw=raw_response, think_used=think_fallback_used)
        # (1b) prose/blank source -> miss carrying the located prose for a human hint
        return make_res("NOT_FOUND", located_context=source_string,
                        raw=raw_response, think_used=think_fallback_used)
    return make_res("FOUND", val=value, label=printed_label, src=source_string,
                    raw=raw_response, think_used=think_fallback_used)
```
**Unchanged:** the `else` branch (`found is False and value is not None`) still returns `ERROR "inconsistent: found is false but value is not null"`. Every other error prefix is unchanged. `source_string`/`value` are the already-`_clean`-ed locals.

---

## Change 2 — `extract/verify.py`: Rule F narrative period tightening (Decision 48)

### 2a. New module-level helper
```python
_PERIOD_TOKEN = re.compile(r'\bQ[1-4]\b|\bFY\d{2}\b', re.IGNORECASE)

def _window_periods(text: str) -> set[str]:
    return {m.group(0).upper() for m in _PERIOD_TOKEN.finditer(text or "")}
```

### 2b. In `verify_cell`, narrative branch, at the point `col_var_matched` is found
After a col variant matches by token-subset, add the Rule-F gate BEFORE returning pass:
```python
if col_var_matched is not None:
    extra = _window_periods(window_text) - _window_periods(col_var_matched)
    if len(extra) > 1:
        narrative_period_ambiguous = True         # >1 period beyond requested -> refuse
        # do NOT return; continue scanning for a cleaner occurrence
    else:
        return VerifyResult(passed=True, mode="narrative", source_string=window_text,
                            matched_row_label=row_var_matched,
                            matched_col_header=col_var_matched, fail_reason=None)
```
Keep the existing `narrative_period_ambiguous = True` in the `else` (no col matched) path. Table mode is **untouched**. Row-token subset is **untouched**. Only the narrative *column/period* confirmation gains the ≤1-extra-period gate.

### 2c. Superseded test
`test_verify_narrative_col_tokens_remain_subset` pins the OLD residual and will now fail. **Replace it** (architect-owned) with the Rule-F tests below and re-pin `test_verify.py`.

---

## Change 3 — `extract/ladder.py`: manual_refs + malfunction raw_response (Decision 47, thread 2)

### 3a. `CellResult` gains `manual_refs: tuple[str, ...] = ()`
Populated on **flagged** results with the `located_context` strings collected during resolution; `()` on sourced results.

### 3b. Collect `located_context` during the sweep
In `resolve_cell`, wherever a `locate` result is `NOT_FOUND`, if `res.located_context` is non-empty, append it to a `manual_refs: list[str]` local (dedup preserving order). This applies in BOTH Pass 1 (Gemma) and Pass 2 (Qwen). A NOT_FOUND still goes to `clean_misses` exactly as today — the only addition is harvesting the hint.

### 3c. Attach on both flag returns
The `flag_reason="not_found"` return AND the `flag_reason="ambiguous: conflicting verified values"` return set `manual_refs=tuple(manual_refs)`. Sourced returns set `manual_refs=()`.

### 3d. `CellMalfunction` carries `raw_response`
Add `raw_response: str` to `CellMalfunction.__init__` and store it. At every `raise CellMalfunction(...)` site, pass `raw_response=res.raw_response` (or `qres.raw_response`). This is the byte-level evidence 3D-1 lacked (thread 2).

### 3e. results schema + persist
`create_results_table`: add `manual_refs TEXT` column (JSON array; nullable). The existing CHECK constraints are unchanged (manual_refs is not part of any CHECK — a flagged row still requires `value IS NULL AND flag_reason IS NOT NULL`). `persist_result`: write `json.dumps(list(result.manual_refs))` into `manual_refs`.

---

## Change 4 — `extract/acceptance.py`: raw_response into the malfunction record (thread 2)

Where `run_acceptance` catches `CellMalfunction` and builds the malfunction dict, add `"raw_response": cm.raw_response`. No other acceptance behaviour changes. (This makes future live runs self-diagnosing without a separate capture instrument.)

---

## Acceptance tests (architect-owned; agent implements to pass, never edits)

**`tests/extract/test_extract.py` — additions (fake client, no live model):**
- `_is_clean_numeric`: True for `"1,756"`, `"19.4"`, `"₹229 crore"`, `"(2.18)"`, `"$544"`, `"544"`; False for `"Aluminium-specific GHG intensity declined to 19.20 tCO₂e per tonne"`, `""`, `"19.20 tCO₂e per tonne"`, `None`, `"n/a"`.
- 1a empty-string: client returns `{found:true,value:"",source_string:"1,756",...}` → outcome `FOUND`, `value=="1,756"`, `source_string=="1,756"`.
- 1a null: `{found:true,value:null,source_string:"19.4"}` → `FOUND`, `value=="19.4"`.
- 1b prose: `{found:true,value:null,source_string:"…declined to 19.20 tCO₂e per tonne"}` → `NOT_FOUND`, `located_context` == that prose, `value is None`.
- 1b empty source: `{found:true,value:null,source_string:null}` → `NOT_FOUND`, `located_context is None`.
- other-inconsistent unchanged: `{found:false,value:"5"}` → `ERROR`, error starts `"inconsistent:"`.
- normal FOUND unchanged: `{found:true,value:"907",source_string:"907"}` → `FOUND`, `value=="907"`.

**`tests/extract/test_verify.py` — Rule F (replace the superseded residual test):**
- single comparison passes: narrative page text `"... in Q1 FY26 EBITDA was 229 versus Q1 FY25 ..."`, spec value `"229"`, row matches, col variant `"Q1 FY26"` → `passed=True, mode="narrative"`.
- two-plus extra periods fail: window containing the requested period + two other FY tokens → `passed=False, fail_reason="period_ambiguous"`.
- flattened-table shape fails: page text `"GHG Emission Intensity Aluminium (tCO2e/MT)# 19.4 19.39 19.21 19.2 FY26 FY25 FY24 FY23"`, spec value `"19.4"`, row variant `"GHG intensity"`, col `"FY26"` → `passed=False` (period_ambiguous). Same page, value `"19.20"` → also `passed=False`.
- table mode unaffected: an existing table-mode pass still passes (keep/retain the corpus table tests green).

**`tests/extract/test_ladder.py` — additions:**
- 1a page sources through verify: a hit whose fake locate returns the 1a shape and whose page verifies → `CellResult.state=="sourced"`, correct value, `manual_refs==()`.
- 1b page contributes a manual ref: a hit whose locate returns 1b (NOT_FOUND + located_context) and no other page verifies → `state=="flagged"`, `flag_reason=="not_found"`, the prose is in `manual_refs`.
- malfunction carries raw: a hit whose locate returns `found=false,value≠null` → `CellMalfunction` raised, `.raw_response` non-empty.
- results round-trip: persist a flagged CellResult with `manual_refs` → read back the JSON column.

**`tests/extract/test_acceptance_3d.py` — addition:**
- malfunction record includes `raw_response` (non-empty) for a scripted `found=false,value≠null` page.

---

## Definition of done
1. Agent pastes its scoped run (`pytest tests/extract/test_extract.py tests/extract/test_verify.py tests/extract/test_ladder.py tests/extract/test_acceptance_3d.py`), `git status --porcelain`, all sacred hashes, and attaches `git diff` as a file.
2. Owner line-reads the diff (the gate proves tests, reading proves the code).
3. Owner runs the **full suite** from a clean terminal.
4. Owner re-runs 3D-2 (Ollama up): expected **14/17 both k, 0 wrong, 2/2 traps, all checks green**, with `manual_refs` populated on the GHG/novelis/downstream_per_tonne flags and `raw_response` present on any malfunction record.
5. Re-pin `test_verify.py`, `test_extract.py`, `test_ladder.py`, `test_acceptance_3d.py` (Method A) in PROJECT_STATE. Record the commit SHA. Phase 3 closes: **firewall-green / count-sub-bar (14/17), Decision 49.**
