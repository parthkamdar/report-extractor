"""extract/extract.py — Gemma/Qwen call layer over Ollama (Packet 3B)"""

from dataclasses import dataclass
import json
import re
import time
from typing import Literal, Optional, Protocol

OLLAMA_CHAT_URL = "http://localhost:11434/api/chat"
MAX_PAGE_CHARS = 12000
DEFAULT_NUM_PREDICT = 400
DEFAULT_NUM_CTX = 8192
DEFAULT_TIMEOUT_S = 300.0
KEEP_ALIVE = "15m"


@dataclass(frozen=True)
class LocateRequest:
    metric: str
    segment: str
    period: str
    page_text: str
    snippet_id: int  # echo-only
    filename: str  # echo-only
    page_number: int  # echo-only, 1-based


@dataclass(frozen=True)
class LocateResult:
    outcome: Literal["FOUND", "NOT_FOUND", "ERROR"]
    value: Optional[str]
    printed_label: Optional[str]
    source_string: Optional[str]
    snippet_id: int
    filename: str
    page_number: int
    model: str
    error: Optional[str]  # non-None iff outcome == "ERROR"
    raw_response: str  # populated on EVERY outcome
    think_fallback_used: bool
    elapsed_s: float
    located_context: Optional[str] = None


class ModelClient(Protocol):
    def post(self, url: str, body: dict, timeout_s: float) -> tuple[int, dict]:
        ...


RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "value": {"type": ["string", "null"]},
        "printed_label": {"type": ["string", "null"]},
        "source_string": {"type": ["string", "null"]},
    },
    "required": ["found", "value", "printed_label", "source_string"],
}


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


def _clean(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    s = v.strip()
    return s or None


_DECOR = re.compile(
    r'\b(?:INR|USD|Rs\.?|RS|crores?|lakhs?|thousands?|'
    r'millions?|mn|billions?|bn)\b',
    re.IGNORECASE,
)


def _is_clean_numeric(s: object) -> bool:
    """True iff s is ONLY a number (+ allowed currency/scale/%/paren/sign
    decoration). Any leftover letter => prose => False (fail-closed).
    parse_value alone is insufficient — it scrapes a number out of a sentence."""
    from extract.verify import parse_value  # already a dependency-safe import

    if not isinstance(s, str):
        return False
    t = s.strip()
    if not t or parse_value(t) is None:
        return False
    r = _DECOR.sub(" ", t)
    r = re.sub(r"[0-9\u20b9$%()+\-,.\s]", " ", r)
    return not re.search(r"[A-Za-z]", r)


def locate(
    request: LocateRequest,
    *,
    client: ModelClient,
    model: str,
    num_predict: int = DEFAULT_NUM_PREDICT,
    num_ctx: int = DEFAULT_NUM_CTX,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> LocateResult:
    start_time = time.perf_counter()

    def make_res(
        outcome: Literal["FOUND", "NOT_FOUND", "ERROR"],
        val: Optional[str] = None,
        label: Optional[str] = None,
        src: Optional[str] = None,
        err: Optional[str] = None,
        raw: str = "",
        think_used: bool = False,
        located_context: Optional[str] = None,
    ) -> LocateResult:
        return LocateResult(
            outcome=outcome,
            value=val,
            printed_label=label,
            source_string=src,
            snippet_id=request.snippet_id,
            filename=request.filename,
            page_number=request.page_number,
            model=model,
            error=err,
            raw_response=raw,
            think_fallback_used=think_used,
            elapsed_s=time.perf_counter() - start_time,
            located_context=located_context,
        )

    if len(request.page_text) > MAX_PAGE_CHARS:
        return make_res(
            "ERROR",
            err=f"input_too_large: page_text length {len(request.page_text)} exceeds max {MAX_PAGE_CHARS}",
        )

    user_content = (
        f"{request.page_text}\n\n---\n"
        f"Requested metric: {request.metric}\n"
        f"Segment: {request.segment}\n"
        f"Period: {request.period}\n"
        "Locate this exact metric. If it is not present on this page for this "
        "segment and period, return found=false."
    )

    body = {
        "model": model,
        "stream": False,
        "format": RESPONSE_SCHEMA,
        "think": False,
        "options": {
            "temperature": 0,
            "num_ctx": num_ctx,
            "num_predict": num_predict,
        },
        "keep_alive": KEEP_ALIVE,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
    }

    think_fallback_used = False
    try:
        status_code, resp_dict = client.post(OLLAMA_CHAT_URL, body, timeout_s)
        if status_code == 400:
            think_fallback_used = True
            fallback_body = dict(body)
            fallback_body.pop("think", None)
            status_code, resp_dict = client.post(
                OLLAMA_CHAT_URL, fallback_body, timeout_s
            )
    except Exception as e:
        return make_res(
            "ERROR", err=f"transport: {e}", think_used=think_fallback_used
        )

    if status_code != 200:
        if isinstance(resp_dict, (dict, list)):
            raw_body = json.dumps(resp_dict)
        else:
            raw_body = str(resp_dict) if resp_dict else ""
        return make_res(
            "ERROR",
            err=f"http_status: HTTP {status_code}",
            raw=raw_body,
            think_used=think_fallback_used,
        )

    raw_response = ""
    if isinstance(resp_dict, dict) and "message" in resp_dict:
        msg = resp_dict["message"]
        if isinstance(msg, dict):
            content_field = msg.get("content")
            thinking_field = msg.get("thinking")
            if isinstance(content_field, str) and content_field.strip():
                raw_response = content_field
            elif isinstance(thinking_field, str) and thinking_field.strip():
                raw_response = thinking_field
            elif isinstance(content_field, str):
                raw_response = content_field

    if not isinstance(resp_dict, dict) or "message" not in resp_dict:
        return make_res(
            "ERROR",
            err="schema_violation: response missing 'message' object",
            raw=raw_response,
            think_used=think_fallback_used,
        )

    msg = resp_dict["message"]
    if not isinstance(msg, dict):
        return make_res(
            "ERROR",
            err="schema_violation: 'message' is not an object",
            raw=raw_response,
            think_used=think_fallback_used,
        )

    content = msg.get("content")
    if not isinstance(content, str) or not content.strip():
        return make_res(
            "ERROR",
            err="empty_content: response content is empty",
            raw=raw_response,
            think_used=think_fallback_used,
        )

    try:
        data = json.loads(content)
    except Exception as e:
        return make_res(
            "ERROR",
            err=f"json_parse: {e}",
            raw=raw_response,
            think_used=think_fallback_used,
        )

    if not isinstance(data, dict):
        return make_res(
            "ERROR",
            err=f"schema_violation: JSON payload is not an object (got {type(data).__name__})",
            raw=raw_response,
            think_used=think_fallback_used,
        )

    for field in ("found", "value", "printed_label", "source_string"):
        if field not in data:
            return make_res(
                "ERROR",
                err=f"schema_violation: missing required field '{field}'",
                raw=raw_response,
                think_used=think_fallback_used,
            )

    if not isinstance(data["found"], bool):
        return make_res(
            "ERROR",
            err="schema_violation: 'found' field must be a boolean",
            raw=raw_response,
            think_used=think_fallback_used,
        )

    for field in ("value", "printed_label", "source_string"):
        val = data[field]
        if val is not None and not isinstance(val, str):
            return make_res(
                "ERROR",
                err=f"schema_violation: '{field}' field must be string or null",
                raw=raw_response,
                think_used=think_fallback_used,
            )

    found = data["found"]
    value = _clean(data["value"])
    printed_label = _clean(data["printed_label"])
    source_string = _clean(data["source_string"])

    if found is True:
        if value is None:
            # (1a) clean-numeric source_string -> recover the value, flow through verify unchanged
            if source_string is not None and _is_clean_numeric(source_string):
                return make_res(
                    "FOUND",
                    val=source_string,
                    label=printed_label,
                    src=source_string,
                    raw=raw_response,
                    think_used=think_fallback_used,
                )
            # (1b) prose/blank source -> miss carrying the located prose for a human hint
            return make_res(
                "NOT_FOUND",
                located_context=source_string,
                raw=raw_response,
                think_used=think_fallback_used,
            )
        return make_res(
            "FOUND",
            val=value,
            label=printed_label,
            src=source_string,
            raw=raw_response,
            think_used=think_fallback_used,
        )
    else:  # found is False
        if value is not None:
            return make_res(
                "ERROR",
                err="inconsistent: found is false but value is not null",
                raw=raw_response,
                think_used=think_fallback_used,
            )
        return make_res(
            "NOT_FOUND",
            val=None,
            label=None,
            src=None,
            raw=raw_response,
            think_used=think_fallback_used,
        )


