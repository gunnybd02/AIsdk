"""The OpenAI-compatible provider: what it sends, what it understands, how it fails, and how reasoning travels unchanged."""
import asyncio
import json

import pytest

from aisdk.adapters.anthropic import HttpResponse, StreamingResponse, TransportError
from aisdk.adapters.openai_compat import OpenAICompatProvider
from aisdk.contract import Message, ModelRequest, TextPart, ToolCallPart, ToolResultPart, ToolSpec
from aisdk.contract.errors import (
    AuthError, ConfigError, InvalidRequestError, ModelTimeoutError, RateLimitError, ServerError,
)
from aisdk.core.agent import Agent
from aisdk.core.tools import function_tool
from aisdk.ports.model import ModelProvider


def run(coro):
    return asyncio.run(coro)


class FakeTransport:
    """Answers from a script and keeps what it was sent."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.sent = []

    def _next(self):
        item = self.answers.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    async def post(self, url, headers, body, timeout):
        self.sent.append({"url": url, "headers": dict(headers), "body": json.loads(body), "raw": body})
        return self._next()

    async def open_stream(self, url, headers, body, timeout):
        self.sent.append({"url": url, "headers": dict(headers), "body": json.loads(body), "raw": body})
        item = self._next()
        if isinstance(item, StreamingResponse):
            return item
        return item


def ok(payload):
    return HttpResponse(status=200, headers={}, body=json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def provider(transport, provider_id="openrouter", **kw):
    kw.setdefault("api_key", "proxy-injected")
    kw.setdefault("base_url", "https://openrouter.ai/api/v1")
    return OpenAICompatProvider(provider_id, transport=transport, **kw)


MODEL = "openrouter/deepseek/deepseek-v4.1-flash-1017"
DETAILS = [{"type": "reasoning.text", "text": "s t r a w b e r r y. r at 3,8,9 → 3 ✓", "format": "unknown", "index": 0}]
ANSWER = {
    "id": "gen-123", "provider": "Sail Research", "model": "deepseek/deepseek-v4.1-flash-1017",
    "choices": [{"index": 0, "finish_reason": "stop", "message": {
        "role": "assistant", "content": "3", "reasoning": "…", "reasoning_details": DETAILS}}],
    "usage": {"prompt_tokens": 43, "completion_tokens": 85, "cost": 1.76814e-05,
              "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0}},
}


def request(*messages, **kw):
    return ModelRequest(model=MODEL, messages=tuple(messages) or (Message.user("hi"),), **kw)


def body_of(transport):
    return transport.sent[-1]["body"]


# --- the request ------------------------------------------------------------------------------------------------------
def test_a_provider_is_a_model_provider_and_needs_a_key(monkeypatch):
    for name in ("OPENROUTER_API_KEY", "OPENROUTERKEY1"):  # the machine running the tests may have a real key set
        monkeypatch.delenv(name, raising=False)
    assert isinstance(provider(FakeTransport()), ModelProvider)
    with pytest.raises(ConfigError, match="no API key for OpenRouter: pass api_key= or set OPENROUTER_API_KEY or OPENROUTERKEY1"):
        OpenAICompatProvider("openrouter", api_key_env=("OPENROUTER_API_KEY", "OPENROUTERKEY1"))


def test_the_key_comes_from_the_first_variable_that_is_set(monkeypatch):
    monkeypatch.delenv("FIRST_KEY", raising=False)
    monkeypatch.setenv("SECOND_KEY", "from-second")
    t = FakeTransport(ok(ANSWER))
    run(OpenAICompatProvider("openrouter", api_key_env=("FIRST_KEY", "SECOND_KEY"), transport=t).complete(request()))
    assert t.sent[0]["headers"]["authorization"] == "Bearer from-second"


def test_the_body_has_model_without_the_provider_prefix_messages_and_the_url_and_headers():
    t = FakeTransport(ok(ANSWER))
    run(provider(t, headers={"X-Title": "demo"}).complete(request(Message.user("hello ✓"), max_tokens=64, temperature=0.2)))
    sent = t.sent[0]
    assert sent["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert sent["headers"]["content-type"] == "application/json" and sent["headers"]["X-Title"] == "demo"
    assert sent["body"]["model"] == "deepseek/deepseek-v4.1-flash-1017", "the model keeps its own slash"
    assert sent["body"]["messages"] == [{"role": "user", "content": "hello ✓"}]
    assert sent["body"]["max_tokens"] == 64 and sent["body"]["temperature"] == 0.2 and "stream" not in sent["body"]
    assert "hello ✓".encode("utf-8") in sent["raw"], "non-ASCII text is sent as it is, not escaped"


def test_system_text_tools_tool_calls_and_tool_results_are_mapped_in_order():
    call = ToolCallPart(id="call_1", name="add", arguments={"a": 1, "b": 2})
    messages = (Message.user("add"), Message(role="assistant", content=(TextPart(text="calling"), call)),
                Message(role="user", content=(ToolResultPart(call_id="call_1", content="3"),
                                              TextPart(text="and then?"))))
    tool = ToolSpec(name="add", description="Add.", input_schema={"type": "object", "properties": {"a": {"type": "integer"}}})
    t = FakeTransport(ok(ANSWER))
    run(provider(t).complete(request(*messages, system=(TextPart(text="Be brief."), TextPart(text="Be kind.")), tools=(tool,))))
    body = body_of(t)
    assert body["messages"] == [
        {"role": "system", "content": "Be brief.Be kind."},
        {"role": "user", "content": "add"},
        {"role": "assistant", "content": "calling", "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": "add", "arguments": '{"a": 1, "b": 2}'}}]},
        {"role": "tool", "tool_call_id": "call_1", "content": "3"},
        {"role": "user", "content": "and then?"},
    ]
    assert body["tools"] == [{"type": "function", "function": {"name": "add", "description": "Add.", "parameters": tool.input_schema}}]


def test_an_assistant_message_with_only_tool_calls_has_null_content():
    call = ToolCallPart(id="c", name="t", arguments={})
    t = FakeTransport(ok(ANSWER))
    run(provider(t).complete(request(Message.user("x"), Message(role="assistant", content=(call,)),
                                     Message(role="user", content=(ToolResultPart(call_id="c", content="ok"),)))))
    assert body_of(t)["messages"][1]["content"] is None


def test_the_provider_is_pinned_with_only_and_no_fallbacks_and_reasoning_and_usage_are_asked_for():
    t = FakeTransport(ok(ANSWER))
    options = {"only": ["sail-research/fp4/us"], "allow_fallbacks": False, "reasoning": True}
    run(provider(t, options=options).complete(request()))
    body = body_of(t)
    assert body["provider"] == {"only": ["sail-research/fp4/us"], "allow_fallbacks": False}
    assert body["reasoning"] == {"enabled": True} and body["usage"] == {"include": True}


def test_a_whole_provider_object_merges_under_the_named_keys_and_reasoning_can_be_an_object():
    t = FakeTransport(ok(ANSWER))
    options = {"provider": {"sort": "price", "allow_fallbacks": True}, "allow_fallbacks": False, "order": ["deepinfra/fp8"],
               "reasoning": {"effort": "low"}, "body": {"top_p": 0.5}}
    run(provider(t, options=options).complete(request()))
    body = body_of(t)
    assert body["provider"] == {"sort": "price", "allow_fallbacks": False, "order": ["deepinfra/fp8"]}
    assert body["reasoning"] == {"effort": "low"} and body["top_p"] == 0.5


def test_without_options_nothing_extra_is_sent_and_other_apis_do_not_get_the_usage_field():
    t = FakeTransport(ok(ANSWER), ok(ANSWER))
    run(provider(t).complete(request()))
    assert set(body_of(t)) == {"model", "messages", "max_tokens", "usage"}
    run(provider(t, provider_id="openai", base_url="https://api.openai.com/v1").complete(request()))
    assert set(body_of(t)) == {"model", "messages", "max_tokens"}
    assert t.sent[1]["url"] == "https://api.openai.com/v1/chat/completions"


def test_the_request_extra_is_added_but_never_overrides_what_the_adapter_set():
    t = FakeTransport(ok(ANSWER))
    run(provider(t).complete(request(extra={"seed": 7, "max_tokens": 1})))
    assert body_of(t)["seed"] == 7 and body_of(t)["max_tokens"] == 4096


def test_a_misspelt_option_is_an_error_naming_it_and_listing_the_real_ones():
    with pytest.raises(ConfigError, match=r"unknown option for OpenRouter: allow_fallback;.*allow_fallbacks"):
        provider(FakeTransport(), options={"allow_fallback": False})


# --- reasoning travels back unchanged ---------------------------------------------------------------------------------
def test_reasoning_details_and_the_serving_host_are_kept_in_extra():
    response = run(provider(FakeTransport(ok(ANSWER))).complete(request()))
    assert response.extra == {"reasoning_details": DETAILS, "served_by": "Sail Research"} and response.text == "3"


def test_reasoning_details_go_back_in_the_next_request_exactly_as_they_came():
    first = run(provider(FakeTransport(ok(ANSWER))).complete(request()))
    assistant = Message(role="assistant", content=first.content, extra=first.extra)
    t = FakeTransport(ok(ANSWER))
    run(provider(t).complete(request(Message.user("hi"), assistant, Message.user("Are you sure? Think carefully."))))
    sent_assistant = body_of(t)["messages"][1]
    assert sent_assistant["role"] == "assistant" and sent_assistant["content"] == "3"
    assert json.dumps(sent_assistant["reasoning_details"], ensure_ascii=False, sort_keys=True) == json.dumps(
        DETAILS, ensure_ascii=False, sort_keys=True)
    assert sent_assistant["reasoning_details"] == DETAILS and "served_by" not in sent_assistant


def test_an_agent_carries_the_reasoning_from_one_run_step_to_the_next_with_tools_in_between():
    first = dict(ANSWER, choices=[{"index": 0, "finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": None, "reasoning_details": DETAILS,
        "tool_calls": [{"id": "call_9", "type": "function", "function": {"name": "add", "arguments": '{"a": 2, "b": 3}'}}]}}])
    t = FakeTransport(ok(first), ok(ANSWER))

    @function_tool
    def add(a: int, b: int) -> int:
        """Add."""
        return a + b

    result = run(Agent(model=MODEL, providers=[provider(t)], tools=[add]).run("2+3?"))
    second_call = t.sent[1]["body"]["messages"]
    assert second_call[1]["reasoning_details"] == DETAILS and second_call[1]["tool_calls"][0]["id"] == "call_9"
    assert second_call[2] == {"role": "tool", "tool_call_id": "call_9", "content": "5"}
    assert result.stop == "completed" and result.messages[1].extra["served_by"] == "Sail Research"


def test_a_message_with_no_reasoning_sends_no_reasoning_field():
    t = FakeTransport(ok(ANSWER))
    run(provider(t).complete(request(Message.user("a"), Message.assistant("b"), Message.user("c"))))
    assert "reasoning_details" not in body_of(t)["messages"][1]


# --- reading the answer -----------------------------------------------------------------------------------------------
def test_usage_has_the_cached_tokens_the_cost_and_cache_writes():
    raw = dict(ANSWER, usage={"prompt_tokens": 1000, "completion_tokens": 20, "cost": 0.0005,
                              "prompt_tokens_details": {"cached_tokens": 800, "cache_write_tokens": 150}})
    usage = run(provider(FakeTransport(ok(raw))).complete(request())).usage
    assert (usage.input_tokens, usage.output_tokens, usage.cache_read_tokens, usage.cache_write_tokens) == (1000, 20, 800, 150)
    assert usage.cost_usd == 0.0005 and usage.cache_hit_rate == 0.8


def test_a_missing_or_odd_usage_is_zero_not_an_error_and_an_unknown_cost_stays_unknown():
    for usage in (None, "nope", {}, {"cost": "free"}, {"cost": True}):
        got = run(provider(FakeTransport(ok(dict(ANSWER, usage=usage)))).complete(request())).usage
        assert got.input_tokens == 0 and got.cost_usd is None


def test_tool_calls_are_read_and_bad_json_arguments_do_not_crash_the_run():
    message = {"role": "assistant", "content": "ok", "tool_calls": [
        {"id": "a", "type": "function", "function": {"name": "x", "arguments": '{"n": 1}'}},
        {"id": "b", "type": "function", "function": {"name": "y", "arguments": "{broken"}},
        {"id": "c", "type": "function", "function": {"name": "z", "arguments": ""}}]}
    raw = dict(ANSWER, choices=[{"index": 0, "finish_reason": "stop", "message": message}])
    response = run(provider(FakeTransport(ok(raw))).complete(request()))
    assert [(c.id, c.name, c.arguments) for c in response.tool_calls] == [
        ("a", "x", {"n": 1}), ("b", "y", {"__invalid_json__": "{broken"}), ("c", "z", {})]
    assert response.stop_reason == "tool_use" and response.text == "ok"


@pytest.mark.parametrize("finish, expected", [("stop", "end_turn"), ("length", "max_tokens"), ("content_filter", "other"),
                                              (None, "other"), ("tool_calls", "tool_use")])
def test_finish_reasons_map_to_stop_reasons(finish, expected):
    raw = dict(ANSWER, choices=[{"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": "x"}}])
    assert run(provider(FakeTransport(ok(raw))).complete(request())).stop_reason == expected


# --- failures ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("status, kind", [(401, AuthError), (403, AuthError), (429, RateLimitError), (400, InvalidRequestError),
                                          (402, InvalidRequestError), (404, InvalidRequestError), (500, ServerError),
                                          (503, ServerError), (408, ServerError)])
def test_http_statuses_become_the_right_kind_of_error_with_the_message_of_the_api(status, kind):
    body = json.dumps({"error": {"message": "a reason ✓", "code": status}}).encode()
    t = FakeTransport(HttpResponse(status=status, headers={"Retry-After": "7"}, body=body))
    with pytest.raises(kind, match="OpenRouter API .*a reason ✓") as caught:
        run(provider(t).complete(request()))
    assert caught.value.status == status
    if kind in (RateLimitError, ServerError) and status != 408:
        assert caught.value.retry_after == 7.0


def test_an_error_inside_a_200_answer_is_an_error_not_an_empty_answer():
    for raw, kind in ((dict(error={"code": 429, "message": "slow down"}), RateLimitError),
                      (dict(choices=[{"error": {"code": 502, "message": "host failed"}}]), ServerError),
                      (dict(error={"code": 401, "message": "bad key"}), AuthError)):
        with pytest.raises(kind):
            run(provider(FakeTransport(ok(raw))).complete(request()))


def test_garbage_is_a_server_error_and_a_dead_connection_is_a_timeout_or_server_error():
    for body in (b"<html>", b"[1,2]", json.dumps({"choices": []}).encode(), json.dumps({"choices": [{"message": {"tool_calls": [{}]}}]}).encode()):
        with pytest.raises(ServerError):
            run(provider(FakeTransport(HttpResponse(status=200, headers={}, body=body))).complete(request()))
    with pytest.raises(ModelTimeoutError):
        run(provider(FakeTransport(TransportError("no data", timeout=True))).complete(request()))
    with pytest.raises(ServerError, match="refused"):
        run(provider(FakeTransport(TransportError("refused"))).complete(request()))


# --- streaming --------------------------------------------------------------------------------------------------------
def stream_of(events, *, split=7, status=200):
    raw = "".join(f"data: {e}\n\n" if not e.startswith(":") else f"{e}\n\n" for e in events).encode("utf-8")
    pieces = [raw[i:i + split] for i in range(0, len(raw), split)]

    async def chunks():
        for p in pieces:
            yield p

    return StreamingResponse(status=status, headers={}, chunks=chunks())


def chunk(delta=None, finish=None, **top):
    return json.dumps({"id": "gen-1", "choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish}], **top}, ensure_ascii=False)


async def collect(p, req):
    return [c async for c in p.stream(req)]


def test_a_streamed_answer_gives_text_pieces_then_the_whole_answer_with_usage_and_the_host():
    events = [": OPENROUTER PROCESSING", chunk({"role": "assistant", "content": "Hel"}, provider="Sail Research"),
              chunk({"content": "lo ✓"}), chunk({}, "stop"),
              json.dumps({"id": "gen-1", "choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 3, "cost": 0.001}}),
              "[DONE]"]
    t = FakeTransport(stream_of(events, split=5))
    chunks = run(collect(provider(t), request()))
    assert [c.text for c in chunks if c.type == "text_delta"] == ["Hel", "lo ✓"]
    done = chunks[-1]
    assert done.type == "done" and done.response.text == "Hello ✓" and done.response.stop_reason == "end_turn"
    assert done.response.usage.input_tokens == 9 and done.response.usage.cost_usd == 0.001
    assert done.response.extra == {"served_by": "Sail Research"} and done.response.raw_id == "gen-1"
    assert t.sent[0]["body"]["stream"] is True and t.sent[0]["body"]["stream_options"] == {"include_usage": True}


def test_a_streamed_tool_call_is_put_together_from_its_fragments_in_order():
    events = [chunk({"tool_calls": [{"index": 0, "id": "c1", "type": "function", "function": {"name": "add", "arguments": ""}}]}),
              chunk({"tool_calls": [{"index": 0, "function": {"arguments": '{"a": 1,'}}]}),
              chunk({"tool_calls": [{"index": 1, "id": "c2", "function": {"name": "mul", "arguments": '{"x": 2}'}}]}),
              chunk({"tool_calls": [{"index": 0, "function": {"arguments": ' "b": 2}'}}]}), chunk({}, "tool_calls"), "[DONE]"]
    chunks = run(collect(provider(FakeTransport(stream_of(events, split=11))), request()))
    deltas = [c for c in chunks if c.type == "tool_call_delta"]
    assert [(d.index, d.name) for d in deltas if d.name] == [(0, "add"), (1, "mul")]
    response = chunks[-1].response
    assert [(c.id, c.name, c.arguments) for c in response.tool_calls] == [("c1", "add", {"a": 1, "b": 2}), ("c2", "mul", {"x": 2})]
    assert response.stop_reason == "tool_use"


def test_streamed_reasoning_fragments_are_joined_into_the_detail_that_would_have_come_whole():
    events = [chunk({"reasoning_details": [{"type": "reasoning.text", "text": "Let's ", "index": 0, "format": "unknown"}]}),
              chunk({"reasoning_details": [{"type": "reasoning.text", "text": "count ✓", "index": 0}]}),
              chunk({"reasoning_details": [{"type": "reasoning.encrypted", "data": "AbC==", "index": 1}]}),
              chunk({"content": "3"}), chunk({}, "stop"), "[DONE]"]
    response = run(collect(provider(FakeTransport(stream_of(events, split=9))), request()))[-1].response
    assert response.extra["reasoning_details"] == [
        {"type": "reasoning.text", "text": "Let's count ✓", "index": 0, "format": "unknown"},
        {"type": "reasoning.encrypted", "data": "AbC==", "index": 1}]


def test_a_stream_that_fails_before_it_starts_or_in_the_middle_raises_the_right_error():
    bad = StreamingResponse(status=429, headers={"retry-after": "3"}, chunks=_one(b'{"error": {"message": "slow"}}'))
    with pytest.raises(RateLimitError, match="slow") as caught:
        run(collect(provider(FakeTransport(bad)), request()))
    assert caught.value.retry_after == 3.0
    events = [chunk({"content": "partial"}), json.dumps({"error": {"code": 502, "message": "host died"}})]
    with pytest.raises(ServerError, match="host died"):
        run(collect(provider(FakeTransport(stream_of(events))), request()))
    with pytest.raises(ModelTimeoutError):
        run(collect(provider(FakeTransport(TransportError("stalled", timeout=True))), request()))


def _one(data):
    async def chunks():
        yield data

    return chunks()


def test_an_agent_can_stream_through_the_provider_and_the_events_carry_the_text():
    events = [chunk({"content": "Hi"}), chunk({"content": " there"}), chunk({}, "stop"), "[DONE]"]
    t = FakeTransport(stream_of(events))
    result = run(Agent(model=MODEL, providers=[provider(t)], stream=True).run("hello"))
    assert result.text == "Hi there" and [e.text for e in result.events if e.type == "text_delta"] == ["Hi", " there"]
