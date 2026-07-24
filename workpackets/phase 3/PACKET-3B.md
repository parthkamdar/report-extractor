# PACKET-3B — `extract/extract.py` (Gemma/Qwen call layer)

Phase 3, packet 3B. Per-packet human + architect review (Decisions 19/24).
Architect: Claude. Implementer: Antigravity.

---

## 0. Before you start (Decision 24a — gate-proof)

Run a trivial command (`git rev-parse --short HEAD`), paste the observed output
in your report. If you cannot execute commands, halt to `BLOCKED.md` and stop.
Do not begin implementation.

---

## 1. Objective

One deterministic call layer over Ollama. **One page in, one located-value claim
out.** No retries on outcome, no page selection, no arithmetic, no verification.

This module is the first non-deterministic component in the project. Everything
around it stays deterministic, which is why the model client is injected.

---

## 2. Files

| File | Action |
|---|---|
| `extract/extract.py` | **create** — the module |
| `extract/client.py` | **create** — the real Ollama client, ~15 lines |
| `tests/extract/test_extract.py` | **already provided, do not modify** |
| `tests/extract/conftest.py` | **do not touch** — pinned, sacred |
| everything else | do not touch |

`extract/verify.py` is not imported and not modified.
`retrieval/` is not imported and not modified.

---

## 3. Hard boundaries

1. **Never modify a test, fixture, or ground-truth file** (Decision 25). If a
   test looks wrong, halt to `BLOCKED.md`. Only the architect changes gates.
2. **Never run forbidden commands** (`git reset`, history rewrites). Halt
   instead of improvising, even when the outcome would be correct.
3. **Never write a file to a path other than the one specified.** If the
   specified path seems wrong, halt and say so.
4. Max 5 fix attempts, then halt to `BLOCKED.md`.

---

## 4. Interface contract

```python
OLLAMA_CHAT_URL   = "http://localhost:11434/api/chat"
MAX_PAGE_CHARS    = 12000
DEFAULT_NUM_PREDICT = 400
DEFAULT_NUM_CTX     = 8192
DEFAULT_TIMEOUT_S   = 300.0
KEEP_ALIVE          = "15m"

@dataclass(frozen=True)
class LocateRequest:
    metric: str
    segment: str
    period: str
    page_text: str
    snippet_id: int      # echo-only
    filename: str        # echo-only
    page_number: int     # echo-only, 1-based

@dataclass(frozen=True)
class LocateResult:
    outcome: Literal["FOUND", "NOT_FOUND", "ERROR"]
    value: str | None
    printed_label: str | None
    source_string: str | None
    snippet_id: int
    filename: str
    page_number: int
    model: str
    error: str | None            # non-None iff outcome == "ERROR"
    raw_response: str            # populated on EVERY outcome
    think_fallback_used: bool
    elapsed_s: float

class ModelClient(Protocol):
    def post(self, url: str, body: dict, timeout_s: float) -> tuple[int, dict]: ...

def locate(request: LocateRequest, *, client: ModelClient, model: str,
           num_predict: int = DEFAULT_NUM_PREDICT,
           num_ctx: int = DEFAULT_NUM_CTX,
           timeout_s: float = DEFAULT_TIMEOUT_S) -> LocateResult: ...
```

`model` is a **required keyword with no default**. The ladder (3C) must name the
engine on every call; there is no path where a default silently decides which
model answered. Valid tags: `gemma4:26b` (primary), `qwen3.6:27b` (3C retry).

**Echo-only means echo-only.** `snippet_id`, `filename` and `page_number` are
never interpreted, never formatted into the prompt, never sent to the model.
The model cannot be allowed to assert a location, so it is never shown one.
This is enforced by `test_provenance_fields_never_reach_the_model`.

---

## 5. Prompt and schema — transplanted from spike1, three edits

`RESPONSE_SCHEMA` is spike1's minus the `page` field:

```python
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "found":         {"type": "boolean"},
        "value":         {"type": ["string", "null"]},
        "printed_label": {"type": ["string", "null"]},
        "source_string": {"type": ["string", "null"]},
    },
    "required": ["found", "value", "printed_label", "source_string"],
}
```

`SYSTEM_PROMPT` — copy **byte for byte**:

```python
SYSTEM_PROMPT = (
    "You are a purely extractive data-location engine for financial documents. "
    "You will receive the text of a single document page and one requested metric. "
    "Rules, in order of priority:\n"
    "1. NEVER estimate, compute, infer, or guess a value. You may only report a number "
    "that is printed verbatim in the provided text AND whose printed label means the "
    "same thing as the requested metric.\n"
    "2. The metric must match in CONCEPT, SEGMENT and PERIOD. A number with the right "
    "units but a different concept (e.g. a carbon price per tonne when production cost "
    "per tonne was asked) is NOT a match. A number for the wrong quarter/year or wrong "
    "business segment is NOT a match.\n"
    "3. If no matching number exists on the provided page, return found=false and null "
    "for all other fields. Returning nothing is correct and expected behaviour.\n"
    "4. source_string must be a short exact substring copied character-for-character "
    "from the page, containing the value.\n"
    "Respond only with JSON."
)
```

User message:

```python
f"{page_text}\n\n---\n"
f"Requested metric: {metric}\n"
f"Segment: {segment}\n"
f"Period: {period}\n"
"Locate this exact metric. If it is not present on this page for this "
"segment and period, return found=false."
```

The three edits against spike1, all consequences of single-page calling:
line 2 of the system prompt (`[PAGE n]` scaffolding removed), rule 3
(`provided pages` → `the provided page`), and the closing user line
(`on this page` added). **Rule 2 is verbatim and load-bearing**: Decision 9
establishes that the verify gate cannot catch concept mismatch, so this prompt
rule is the only defence against it until confirm-once mapping exists in Phase 4.

Request body (transplanted, Decision 11):

```python
{
    "model": model,
    "stream": False,
    "format": RESPONSE_SCHEMA,
    "think": False,
    "options": {"temperature": 0, "num_ctx": num_ctx, "num_predict": num_predict},
    "keep_alive": "15m",
    "messages": [{"role": "system", ...}, {"role": "user", ...}],
}
```

---

## 6. Outcome taxonomy

| Outcome | Condition |
|---|---|
| `FOUND` | `found=true` and `value` non-null, non-blank after strip |
| `NOT_FOUND` | `found=false` and no value claimed. A legitimate null — this is what 3C escalates on |
| `ERROR` | everything else |

`ERROR` covers: oversized input, transport failure, timeout, non-200 status,
empty content, unparseable JSON, non-object payload, missing required field,
wrong field type, and **internal inconsistency**.

Error strings are prefixed, and tests assert on the prefix:
`input_too_large:` · `transport:` · `http_status:` · `empty_content:` ·
`json_parse:` · `schema_violation:` · `inconsistent:`

**Inconsistency is `ERROR`, never coerced.** `found=true` with a null or blank
value, and `found=false` with a value, are both malfunctions. 3C escalates on
`NOT_FOUND`, so absorbing a malfunction into a clean miss is exactly how a
broken model would look healthy. That is the failure mode this project exists
to prevent.

**One deliberate exception, and only one:** `found=false` carrying a stray
`printed_label` or `source_string` (but no value) is `NOT_FOUND`, with those two
fields normalised to `None` on the result. Nothing about a *number* is being
claimed, so nothing is being absorbed — and `raw_response` retains the original
text for forensics.

**No degenerate-token denylist.** Spike1's scorer special-cased `":{"`, `","`,
`"{"`. Do not port that. Such content either fails JSON parsing (→ `ERROR`) or
reaches the verify gate and fails as `value_not_on_page`. The firewall already
handles it; a magic-string list would need maintaining forever.

`raw_response` is populated on **every** outcome including `FOUND`. Decision 12
(NuExtract eliminated) only exists because raw output was captured.

---

## 7. Input cap — refuse, never window

`len(page_text) > MAX_PAGE_CHARS` → `ERROR("input_too_large: ...")`, **and the
client is not called at all**. Extract never truncates and never windows;
window policy is the caller's, decided on evidence in 3D. An empty page is a
legitimate `NOT_FOUND`, not an error — call the model normally.

---

## 8. The HTTP-400 `think` fallback

Retained from spike1 as a **transport capability probe, not a retry**:
on status 400, re-issue **once**, with only the `think` key removed, everything
else byte-identical. Set `think_fallback_used=True` whenever it fires. A second
400 is `ERROR`. Any other non-200 status does **not** trigger it.

Safe to keep because it fails visibly: if the model is a thinking model and
`think` is dropped, the budget is consumed and content comes back empty →
`ERROR("empty_content")`, not a silent wrong answer.

---

## 9. `extract/client.py`

The real client. Keep it trivial — this is the one seam a fake cannot cover, so
it must be short enough to verify by eye:

```python
import requests

class OllamaClient:
    def post(self, url: str, body: dict, timeout_s: float) -> tuple[int, dict]:
        r = requests.post(url, json=body, timeout=timeout_s)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}
```

No logic, no retries, no logging, no error interpretation. Everything that can
be tested deterministically lives in `extract.py`. Not covered by the acceptance
suite by design; exercised in 3D.

---

## 10. Acceptance

`tests/extract/test_extract.py` — 47 test functions, **58 collected** (two are
parametrised). Provided complete. Implement to pass; do not edit.

Coverage: request construction and transplant fidelity (13), outcome taxonomy
(19), input cap (3), the 400 fallback (5), provenance echo and forensics (5 + a
5-way parametrisation), purity (3 + an 8-way parametrisation).

**No test may reach a real Ollama instance.** Live-model behaviour is measured
in 3D, where the corpus and scoring exist. A live call inside the gate would
cost reproducibility, which this project cannot trade.

### Gate command (Decision 29c — full suite, real paths, no scoped runs)

```
pytest tests/test_store.py tests/test_parse.py tests/test_ingest_integration.py \
       tests/extract tests/retrieval
```

Expected: **249 passed** (191 existing + 58 new). Runtime ~29 min.
There is no `tests/ingest/` directory. Scoped runs are fine while iterating;
they are not evidence.

### Report must contain (Decisions 24 / 29d)

1. Gate-proof output from §0.
2. **Full** suite output pasted, at the real paths above.
3. `git status --porcelain`.
4. All six sacred-file hashes (five existing + `test_extract.py`), Method A:
   `sed -e 's/[[:space:]]*$//' FILE | sha256sum`
5. `git diff` **attached as a file**, not summarised in prose.

---

## 11. Explicitly out of scope

The escalation ladder and Qwen retry (3C) · calling `verify.py` (3C) · results
persistence and the sourced/derived/flagged state machine (3C) · page selection
or ranking · reading from SQLite · windowing or truncating page text · any
arithmetic · any use of `expected` or `distractors` from `ground_truth.json`.

`extract.py` must never receive any field derived from the answer key, so that
3D cannot quietly score a pipeline that was handed the answers.
