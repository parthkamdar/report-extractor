"""Acceptance tests for extract/extract.py (Packet 3B).

Architect-owned. Agents implement to pass these; agents never modify them.

The model client is injected, so every test here is deterministic and offline.
No test in this file may reach a real Ollama instance. Live-model behaviour is
measured in Phase 3D, not gated here.
"""

import copy
import json

import pytest

from extract.extract import (
    MAX_PAGE_CHARS,
    OLLAMA_CHAT_URL,
    RESPONSE_SCHEMA,
    SYSTEM_PROMPT,
    LocateRequest,
    LocateResult,
    locate,
)


# --------------------------------------------------------------------------
# Fakes and helpers (local to this file — conftest.py is pinned, do not touch)
# --------------------------------------------------------------------------


class FakeClient:
    """Scripted ModelClient. Each scripted item is either (status, payload)
    or an Exception instance, which is raised when that call is reached."""

    def __init__(self, *scripted):
        self._scripted = list(scripted)
        self.calls = []

    def post(self, url, body, timeout_s):
        self.calls.append(
            {"url": url, "body": copy.deepcopy(body), "timeout_s": timeout_s}
        )
        if not self._scripted:
            raise RuntimeError("FakeClient exhausted: unexpected extra call")
        item = self._scripted.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    @property
    def last_body(self):
        return self.calls[-1]["body"]


def chat_ok(content, thinking=None):
    """A 200 response shaped like Ollama's /api/chat reply."""
    message = {"role": "assistant", "content": content}
    if thinking is not None:
        message["thinking"] = thinking
    return (200, {"message": message})


def payload(found=True, value="544", printed_label="EBITDA/tonne",
            source_string="EBITDA/tonne 544"):
    return json.dumps(
        {
            "found": found,
            "value": value,
            "printed_label": printed_label,
            "source_string": source_string,
        }
    )


def make_request(
    page_text="Novelis EBITDA per tonne was reported for the quarter.",
    metric="Novelis EBITDA per tonne",
    segment="Novelis",
    period="Q4 FY26",
    snippet_id=101,
    filename="ER-May26.pdf",
    page_number=4,
):
    return LocateRequest(
        metric=metric,
        segment=segment,
        period=period,
        page_text=page_text,
        snippet_id=snippet_id,
        filename=filename,
        page_number=page_number,
    )


def run(client, request=None, model="gemma4:26b", **kwargs):
    return locate(request or make_request(), client=client, model=model, **kwargs)


# --------------------------------------------------------------------------
# 1. Request construction — the transplanted call must be reproduced exactly
# --------------------------------------------------------------------------


def test_posts_to_ollama_chat_endpoint():
    c = FakeClient(chat_ok(payload()))
    run(c)
    assert c.calls[0]["url"] == OLLAMA_CHAT_URL


def test_model_tag_is_passed_through_verbatim():
    c = FakeClient(chat_ok(payload()))
    run(c, model="qwen3.6:27b")
    assert c.last_body["model"] == "qwen3.6:27b"


def test_decision_11_options_are_transplanted():
    c = FakeClient(chat_ok(payload()))
    run(c)
    body = c.last_body
    assert body["options"]["temperature"] == 0
    assert body["options"]["num_ctx"] == 8192
    assert body["options"]["num_predict"] == 400
    assert body["think"] is False
    assert body["stream"] is False
    assert body["keep_alive"] == "15m"


def test_num_predict_and_num_ctx_are_caller_overridable():
    c = FakeClient(chat_ok(payload()))
    run(c, num_predict=256, num_ctx=4096)
    assert c.last_body["options"]["num_predict"] == 256
    assert c.last_body["options"]["num_ctx"] == 4096


def test_timeout_is_passed_to_the_client():
    c = FakeClient(chat_ok(payload()))
    run(c, timeout_s=42.0)
    assert c.calls[0]["timeout_s"] == 42.0


def test_format_is_the_response_schema():
    c = FakeClient(chat_ok(payload()))
    run(c)
    assert c.last_body["format"] == RESPONSE_SCHEMA


def test_schema_has_exactly_four_fields_and_no_page():
    assert set(RESPONSE_SCHEMA["properties"]) == {
        "found",
        "value",
        "printed_label",
        "source_string",
    }
    assert set(RESPONSE_SCHEMA["required"]) == {
        "found",
        "value",
        "printed_label",
        "source_string",
    }
    assert "page" not in RESPONSE_SCHEMA["properties"]


def test_system_prompt_retains_the_decision_9_concept_rule():
    # Verify cannot catch concept mismatch (Decision 9); this prompt rule is
    # the only defence until confirm-once mapping exists. Transplant verbatim.
    assert "NEVER estimate, compute, infer, or guess a value" in SYSTEM_PROMPT
    assert "must match in CONCEPT, SEGMENT and PERIOD" in SYSTEM_PROMPT
    assert (
        "carbon price per tonne when production cost per tonne was asked"
        in SYSTEM_PROMPT
    )
    assert "Returning nothing is correct and expected behaviour." in SYSTEM_PROMPT


def test_system_prompt_is_single_page_shaped():
    assert "[PAGE" not in SYSTEM_PROMPT
    assert "a single document page" in SYSTEM_PROMPT
    assert "on the provided page" in SYSTEM_PROMPT


def test_messages_are_system_then_user_only():
    c = FakeClient(chat_ok(payload()))
    run(c)
    msgs = c.last_body["messages"]
    assert len(msgs) == 2
    assert msgs[0]["role"] == "system"
    assert msgs[0]["content"] == SYSTEM_PROMPT
    assert msgs[1]["role"] == "user"


def test_user_message_carries_page_text_and_the_three_question_fields():
    req = make_request(page_text="SENTINEL PAGE BODY")
    c = FakeClient(chat_ok(payload()))
    run(c, req)
    user = c.last_body["messages"][1]["content"]
    assert user.count("SENTINEL PAGE BODY") == 1
    assert "Requested metric: Novelis EBITDA per tonne" in user
    assert "Segment: Novelis" in user
    assert "Period: Q4 FY26" in user
    assert "return found=false" in user


def test_no_page_scaffolding_in_the_user_message():
    c = FakeClient(chat_ok(payload()))
    run(c)
    assert "[PAGE" not in c.last_body["messages"][1]["content"]


def test_provenance_fields_never_reach_the_model():
    """filename / page_number / snippet_id are echo-only. The model must not
    be able to assert a location, so it must never be shown one."""
    req = make_request(
        page_text="Shipments and EBITDA per tonne for the segment.",
        snippet_id=987654,
        filename="SENTINELFILE.pdf",
        page_number=4242,
    )
    c = FakeClient(chat_ok(payload()))
    run(c, req)
    blob = json.dumps(c.last_body)
    assert "SENTINELFILE" not in blob
    assert "987654" not in blob
    assert "4242" not in blob


# --------------------------------------------------------------------------
# 2. Outcome taxonomy — FOUND / NOT_FOUND / ERROR
# --------------------------------------------------------------------------


def test_found_maps_every_field():
    c = FakeClient(chat_ok(payload(value="544", printed_label="EBITDA/tonne",
                                   source_string="EBITDA/tonne 544")))
    r = run(c)
    assert isinstance(r, LocateResult)
    assert r.outcome == "FOUND"
    assert r.value == "544"
    assert r.printed_label == "EBITDA/tonne"
    assert r.source_string == "EBITDA/tonne 544"
    assert r.error is None
    assert r.model == "gemma4:26b"


def test_found_strips_surrounding_whitespace_on_value():
    c = FakeClient(chat_ok(payload(value="  544  ")))
    r = run(c)
    assert r.outcome == "FOUND"
    assert r.value == "544"


def test_found_survives_a_null_source_string():
    # source_string is diagnostic only; the gate re-locates the value itself.
    c = FakeClient(chat_ok(payload(source_string=None)))
    r = run(c)
    assert r.outcome == "FOUND"
    assert r.source_string is None


def test_not_found_is_a_legitimate_null():
    c = FakeClient(chat_ok(payload(found=False, value=None,
                                   printed_label=None, source_string=None)))
    r = run(c)
    assert r.outcome == "NOT_FOUND"
    assert r.value is None
    assert r.error is None


def test_not_found_with_stray_label_is_normalised_not_errored():
    """A label on a not-found claim asserts nothing about a number. Drop it
    from the result, keep it in raw_response."""
    c = FakeClient(chat_ok(payload(found=False, value=None,
                                   printed_label="EBITDA/tonne",
                                   source_string="EBITDA/tonne")))
    r = run(c)
    assert r.outcome == "NOT_FOUND"
    assert r.printed_label is None
    assert r.source_string is None
    assert "EBITDA/tonne" in r.raw_response


def test_not_found_with_blank_value_is_not_an_error():
    """A grammar-constrained model may emit "" where the schema allows null.
    Blank means absent — on both branches. If this errored, every trap refusal
    would become an ERROR and 3C's ladder would never fire."""
    c = FakeClient(chat_ok(payload(found=False, value="",
                                   printed_label=None, source_string=None)))
    r = run(c)
    assert r.outcome == "NOT_FOUND"
    assert r.value is None
    assert r.error is None


def test_blank_fields_are_normalised_to_none_on_not_found():
    c = FakeClient(chat_ok(payload(found=False, value="   ",
                                   printed_label="", source_string="  ")))
    r = run(c)
    assert r.outcome == "NOT_FOUND"
    assert (r.value, r.printed_label, r.source_string) == (None, None, None)


def test_found_strips_label_and_source_string():
    """These feed the Phase 4 label map; untrimmed whitespace would ride along."""
    c = FakeClient(chat_ok(payload(value="544",
                                   printed_label="  EBITDA/tonne  ",
                                   source_string="  EBITDA/tonne 544 ")))
    r = run(c)
    assert r.outcome == "FOUND"
    assert r.printed_label == "EBITDA/tonne"
    assert r.source_string == "EBITDA/tonne 544"


def test_found_with_blank_label_gives_none_not_empty_string():
    c = FakeClient(chat_ok(payload(value="544", printed_label="",
                                   source_string="")))
    r = run(c)
    assert r.outcome == "FOUND"
    assert r.printed_label is None
    assert r.source_string is None


def test_is_clean_numeric():
    from extract.extract import _is_clean_numeric
    assert _is_clean_numeric("1,756") is True
    assert _is_clean_numeric("19.4") is True
    assert _is_clean_numeric("₹229 crore") is True
    assert _is_clean_numeric("(2.18)") is True
    assert _is_clean_numeric("$544") is True
    assert _is_clean_numeric("544") is True
    assert _is_clean_numeric("Aluminium-specific GHG intensity declined to 19.20 tCO₂e per tonne") is False
    assert _is_clean_numeric("") is False
    assert _is_clean_numeric("19.20 tCO₂e per tonne") is False
    assert _is_clean_numeric(None) is False
    assert _is_clean_numeric("n/a") is False


def test_1a_recovery_empty_string_clean_numeric():
    c = FakeClient(chat_ok(payload(found=True, value="", source_string="1,756")))
    r = run(c)
    assert r.outcome == "FOUND"
    assert r.value == "1,756"
    assert r.source_string == "1,756"


def test_1a_recovery_null_value_clean_numeric():
    c = FakeClient(chat_ok(payload(found=True, value=None, source_string="19.4")))
    r = run(c)
    assert r.outcome == "FOUND"
    assert r.value == "19.4"
    assert r.source_string == "19.4"


def test_1b_prose_source_string_yields_not_found_with_located_context():
    prose = "Aluminium-specific GHG intensity declined to 19.20 tCO2e per tonne"
    c = FakeClient(chat_ok(payload(found=True, value=None, source_string=prose)))
    r = run(c)
    assert r.outcome == "NOT_FOUND"
    assert r.located_context == prose
    assert r.value is None


def test_1b_empty_source_string_yields_not_found_with_none_context():
    c = FakeClient(chat_ok(payload(found=True, value=None, source_string=None)))
    r = run(c)
    assert r.outcome == "NOT_FOUND"
    assert r.located_context is None
    assert r.value is None


def test_found_false_with_a_value_is_an_error():
    """A malfunction must not be absorbed into a clean miss — 3C escalates on
    NOT_FOUND, so a broken model must never be able to look like one."""
    c = FakeClient(chat_ok(payload(found=False, value="544",
                                   printed_label=None, source_string=None)))
    r = run(c)
    assert r.outcome == "ERROR"
    assert r.error.startswith("inconsistent:")


def test_unparseable_json_is_an_error_and_keeps_the_raw():
    c = FakeClient(chat_ok('{"found": tru'))
    r = run(c)
    assert r.outcome == "ERROR"
    assert r.error.startswith("json_parse:")
    assert r.raw_response == '{"found": tru'


def test_degenerate_decode_is_an_error_not_a_value():
    """Decision 12 was only findable because raw output was captured."""
    c = FakeClient(chat_ok(":{"))
    r = run(c)
    assert r.outcome == "ERROR"
    assert r.raw_response == ":{"


def test_empty_content_is_an_error_and_captures_thinking():
    c = FakeClient(chat_ok("", thinking="let me reason about this at length"))
    r = run(c)
    assert r.outcome == "ERROR"
    assert r.error.startswith("empty_content")
    assert "let me reason" in r.raw_response


def test_json_that_is_not_an_object_is_a_schema_violation():
    c = FakeClient(chat_ok('["found", true]'))
    r = run(c)
    assert r.outcome == "ERROR"
    assert r.error.startswith("schema_violation:")


def test_missing_required_field_is_a_schema_violation():
    c = FakeClient(chat_ok(json.dumps({"found": True, "value": "544"})))
    r = run(c)
    assert r.outcome == "ERROR"
    assert r.error.startswith("schema_violation:")


def test_wrong_type_for_found_is_a_schema_violation():
    c = FakeClient(chat_ok(json.dumps({
        "found": "true", "value": "544",
        "printed_label": None, "source_string": None,
    })))
    r = run(c)
    assert r.outcome == "ERROR"
    assert r.error.startswith("schema_violation:")


def test_wrong_type_for_value_is_a_schema_violation():
    c = FakeClient(chat_ok(json.dumps({
        "found": True, "value": 544,
        "printed_label": None, "source_string": None,
    })))
    r = run(c)
    assert r.outcome == "ERROR"
    assert r.error.startswith("schema_violation:")


def test_non_200_status_is_an_error():
    c = FakeClient((500, {"error": "internal"}))
    r = run(c)
    assert r.outcome == "ERROR"
    assert r.error.startswith("http_status:")
    assert "500" in r.error


def test_transport_exception_is_an_error_not_a_raise():
    c = FakeClient(ConnectionError("connection refused"))
    r = run(c)
    assert r.outcome == "ERROR"
    assert r.error.startswith("transport:")
    assert "connection refused" in r.error


def test_timeout_is_an_error_not_a_raise():
    c = FakeClient(TimeoutError("read timed out"))
    r = run(c)
    assert r.outcome == "ERROR"
    assert r.error.startswith("transport:")


def test_missing_message_key_is_a_schema_violation():
    """A malformed HTTP envelope is not the model contradicting itself.
    `inconsistent:` is reserved for claims about a number."""
    c = FakeClient((200, {}))
    r = run(c)
    assert r.outcome == "ERROR"
    assert r.error.startswith("schema_violation:")


def test_non_dict_message_is_a_schema_violation():
    c = FakeClient((200, {"message": "hello"}))
    r = run(c)
    assert r.outcome == "ERROR"
    assert r.error.startswith("schema_violation:")


def test_http_error_body_is_retained_for_forensics():
    c = FakeClient((500, {"error": "model runner crashed"}))
    r = run(c)
    assert r.outcome == "ERROR"
    assert "model runner crashed" in r.raw_response


# --------------------------------------------------------------------------
# 3. Input cap — extract never windows, it refuses
# --------------------------------------------------------------------------


def test_page_text_at_the_cap_is_still_sent():
    c = FakeClient(chat_ok(payload()))
    r = run(c, make_request(page_text="x" * MAX_PAGE_CHARS))
    assert r.outcome == "FOUND"
    assert len(c.calls) == 1


def test_oversized_page_text_fails_closed_without_calling_the_model():
    c = FakeClient(chat_ok(payload()))
    r = run(c, make_request(page_text="x" * (MAX_PAGE_CHARS + 1)))
    assert r.outcome == "ERROR"
    assert r.error.startswith("input_too_large")
    assert c.calls == []


def test_empty_page_text_still_calls_the_model():
    # An empty page is a legitimate NOT_FOUND, not an error condition.
    c = FakeClient(chat_ok(payload(found=False, value=None,
                                   printed_label=None, source_string=None)))
    r = run(c, make_request(page_text=""))
    assert r.outcome == "NOT_FOUND"
    assert len(c.calls) == 1


# --------------------------------------------------------------------------
# 4. The HTTP-400 `think` fallback — a capability probe, not a retry
# --------------------------------------------------------------------------


def test_http_400_retries_once_without_the_think_key():
    c = FakeClient((400, {"error": "unknown parameter"}), chat_ok(payload()))
    r = run(c)
    assert r.outcome == "FOUND"
    assert len(c.calls) == 2
    assert c.calls[0]["body"]["think"] is False
    assert "think" not in c.calls[1]["body"]
    assert r.think_fallback_used is True


def test_think_fallback_changes_nothing_else_in_the_body():
    c = FakeClient((400, {"error": "unknown parameter"}), chat_ok(payload()))
    run(c)
    first = dict(c.calls[0]["body"])
    second = dict(c.calls[1]["body"])
    first.pop("think")
    assert first == second


def test_second_400_is_an_error():
    c = FakeClient((400, {"error": "nope"}), (400, {"error": "nope"}))
    r = run(c)
    assert r.outcome == "ERROR"
    assert len(c.calls) == 2
    assert r.think_fallback_used is True


def test_non_400_failure_does_not_trigger_the_fallback():
    c = FakeClient((503, {"error": "unavailable"}))
    r = run(c)
    assert r.outcome == "ERROR"
    assert len(c.calls) == 1
    assert r.think_fallback_used is False


def test_think_fallback_is_false_on_a_clean_call():
    c = FakeClient(chat_ok(payload()))
    assert run(c).think_fallback_used is False


# --------------------------------------------------------------------------
# 5. Provenance echo and forensics
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "scripted",
    [
        chat_ok(payload()),
        chat_ok(payload(found=False, value=None, printed_label=None,
                        source_string=None)),
        chat_ok("not json at all"),
        (500, {"error": "internal"}),
        ConnectionError("refused"),
    ],
    ids=["found", "not_found", "json_error", "http_error", "transport_error"],
)
def test_provenance_is_echoed_on_every_outcome(scripted):
    req = make_request(snippet_id=555, filename="AR-FY26.pdf", page_number=282)
    r = run(FakeClient(scripted), req)
    assert r.snippet_id == 555
    assert r.filename == "AR-FY26.pdf"
    assert r.page_number == 282
    assert r.model == "gemma4:26b"


def test_raw_response_is_retained_on_success():
    body = payload()
    r = run(FakeClient(chat_ok(body)))
    assert r.outcome == "FOUND"
    assert r.raw_response == body


def test_elapsed_is_recorded_and_non_negative():
    r = run(FakeClient(chat_ok(payload())))
    assert isinstance(r.elapsed_s, float)
    assert r.elapsed_s >= 0.0


def test_result_is_frozen():
    r = run(FakeClient(chat_ok(payload())))
    with pytest.raises(Exception):
        r.value = "tampered"


# --------------------------------------------------------------------------
# 6. Purity — no hidden state, no escapes
# --------------------------------------------------------------------------


def test_repeated_calls_are_identical_apart_from_timing():
    a = run(FakeClient(chat_ok(payload())))
    b = run(FakeClient(chat_ok(payload())))
    assert (a.outcome, a.value, a.printed_label, a.source_string) == (
        b.outcome, b.value, b.printed_label, b.source_string
    )


def test_request_is_not_mutated():
    req = make_request()
    before = copy.deepcopy(req)
    run(FakeClient(chat_ok(payload())), req)
    assert req == before


@pytest.mark.parametrize(
    "content",
    ["", "null", "[]", "{}", '{"found": null}', "3", '"a string"',
     '{"found": true, "value": [], "printed_label": null, "source_string": null}'],
)
def test_locate_never_raises_on_malformed_payloads(content):
    r = run(FakeClient(chat_ok(content)))
    assert r.outcome == "ERROR"
    assert r.error is not None
