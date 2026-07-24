"""extract/extract.py — Gemma/Qwen call layer over Ollama (Packet 3B)"""

from dataclasses import dataclass
import json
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

    if len(request.page_text) > MAX_PAGE_CHARS:
        return LocateResult(
            outcome="ERROR",
            value=None,
            printed_label=None,
            source_string=None,
            snippet_id=request.snippet_id,
            filename=request.filename,
            page_number=request.page_number,
            model=model,
            error=f"input_too_large: page_text length {len(request.page_text)} exceeds max {MAX_PAGE_CHARS}",
            raw_response="",
            think_fallback_used=False,
            elapsed_s=time.perf_counter() - start_time,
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
        return LocateResult(
            outcome="ERROR",
            value=None,
            printed_label=None,
            source_string=None,
            snippet_id=request.snippet_id,
            filename=request.filename,
            page_number=request.page_number,
            model=model,
            error=f"transport: {e}",
            raw_response="",
            think_fallback_used=think_fallback_used,
            elapsed_s=time.perf_counter() - start_time,
        )

    if status_code != 200:
        return LocateResult(
            outcome="ERROR",
            value=None,
            printed_label=None,
            source_string=None,
            snippet_id=request.snippet_id,
            filename=request.filename,
            page_number=request.page_number,
            model=model,
            error=f"http_status: HTTP {status_code}",
            raw_response="",
            think_fallback_used=think_fallback_used,
            elapsed_s=time.perf_counter() - start_time,
        )

    raw_response = ""
    if isinstance(resp_dict, dict) and "message" in resp_dict:
        msg = resp_dict["message"]
        if isinstance(msg, dict):
            content = msg.get("content")
            thinking = msg.get("thinking")
            if isinstance(content, str) and content.strip():
                raw_response = content
            elif isinstance(thinking, str) and thinking.strip():
                raw_response = thinking
            elif isinstance(content, str):
                raw_response = content

    if not isinstance(resp_dict, dict) or "message" not in resp_dict:
        return LocateResult(
            outcome="ERROR",
            value=None,
            printed_label=None,
            source_string=None,
            snippet_id=request.snippet_id,
            filename=request.filename,
            page_number=request.page_number,
            model=model,
            error="inconsistent: response missing 'message' object",
            raw_response=raw_response,
            think_fallback_used=think_fallback_used,
            elapsed_s=time.perf_counter() - start_time,
        )

    msg = resp_dict["message"]
    if not isinstance(msg, dict):
        return LocateResult(
            outcome="ERROR",
            value=None,
            printed_label=None,
            source_string=None,
            snippet_id=request.snippet_id,
            filename=request.filename,
            page_number=request.page_number,
            model=model,
            error="schema_violation: 'message' is not an object",
            raw_response=raw_response,
            think_fallback_used=think_fallback_used,
            elapsed_s=time.perf_counter() - start_time,
        )

    content = msg.get("content")
    if not isinstance(content, str) or not content.strip():
        return LocateResult(
            outcome="ERROR",
            value=None,
            printed_label=None,
            source_string=None,
            snippet_id=request.snippet_id,
            filename=request.filename,
            page_number=request.page_number,
            model=model,
            error="empty_content: response content is empty",
            raw_response=raw_response,
            think_fallback_used=think_fallback_used,
            elapsed_s=time.perf_counter() - start_time,
        )

    try:
        data = json.loads(raw_response)
    except Exception as e:
        return LocateResult(
            outcome="ERROR",
            value=None,
            printed_label=None,
            source_string=None,
            snippet_id=request.snippet_id,
            filename=request.filename,
            page_number=request.page_number,
            model=model,
            error=f"json_parse: {e}",
            raw_response=raw_response,
            think_fallback_used=think_fallback_used,
            elapsed_s=time.perf_counter() - start_time,
        )

    if not isinstance(data, dict):
        return LocateResult(
            outcome="ERROR",
            value=None,
            printed_label=None,
            source_string=None,
            snippet_id=request.snippet_id,
            filename=request.filename,
            page_number=request.page_number,
            model=model,
            error=f"schema_violation: JSON payload is not an object (got {type(data).__name__})",
            raw_response=raw_response,
            think_fallback_used=think_fallback_used,
            elapsed_s=time.perf_counter() - start_time,
        )

    for field in ("found", "value", "printed_label", "source_string"):
        if field not in data:
            return LocateResult(
                outcome="ERROR",
                value=None,
                printed_label=None,
                source_string=None,
                snippet_id=request.snippet_id,
                filename=request.filename,
                page_number=request.page_number,
                model=model,
                error=f"schema_violation: missing required field '{field}'",
                raw_response=raw_response,
                think_fallback_used=think_fallback_used,
                elapsed_s=time.perf_counter() - start_time,
            )

    if not isinstance(data["found"], bool):
        return LocateResult(
            outcome="ERROR",
            value=None,
            printed_label=None,
            source_string=None,
            snippet_id=request.snippet_id,
            filename=request.filename,
            page_number=request.page_number,
            model=model,
            error="schema_violation: 'found' field must be a boolean",
            raw_response=raw_response,
            think_fallback_used=think_fallback_used,
            elapsed_s=time.perf_counter() - start_time,
        )

    for field in ("value", "printed_label", "source_string"):
        val = data[field]
        if val is not None and not isinstance(val, str):
            return LocateResult(
                outcome="ERROR",
                value=None,
                printed_label=None,
                source_string=None,
                snippet_id=request.snippet_id,
                filename=request.filename,
                page_number=request.page_number,
                model=model,
                error=f"schema_violation: '{field}' field must be string or null",
                raw_response=raw_response,
                think_fallback_used=think_fallback_used,
                elapsed_s=time.perf_counter() - start_time,
            )

    found = data["found"]
    value = data["value"]
    printed_label = data["printed_label"]
    source_string = data["source_string"]

    if found is True:
        if value is None or not value.strip():
            return LocateResult(
                outcome="ERROR",
                value=None,
                printed_label=None,
                source_string=None,
                snippet_id=request.snippet_id,
                filename=request.filename,
                page_number=request.page_number,
                model=model,
                error="inconsistent: found is true but value is null or blank",
                raw_response=raw_response,
                think_fallback_used=think_fallback_used,
                elapsed_s=time.perf_counter() - start_time,
            )
        return LocateResult(
            outcome="FOUND",
            value=value.strip(),
            printed_label=printed_label,
            source_string=source_string,
            snippet_id=request.snippet_id,
            filename=request.filename,
            page_number=request.page_number,
            model=model,
            error=None,
            raw_response=raw_response,
            think_fallback_used=think_fallback_used,
            elapsed_s=time.perf_counter() - start_time,
        )
    else:  # found is False
        if value is not None:
            return LocateResult(
                outcome="ERROR",
                value=None,
                printed_label=None,
                source_string=None,
                snippet_id=request.snippet_id,
                filename=request.filename,
                page_number=request.page_number,
                model=model,
                error="inconsistent: found is false but value is not null",
                raw_response=raw_response,
                think_fallback_used=think_fallback_used,
                elapsed_s=time.perf_counter() - start_time,
            )
        return LocateResult(
            outcome="NOT_FOUND",
            value=None,
            printed_label=None,
            source_string=None,
            snippet_id=request.snippet_id,
            filename=request.filename,
            page_number=request.page_number,
            model=model,
            error=None,
            raw_response=raw_response,
            think_fallback_used=think_fallback_used,
            elapsed_s=time.perf_counter() - start_time,
        )
