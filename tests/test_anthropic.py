"""The Anthropic adapter, against canned answers and against a small HTTP server on this machine. No call leaves the machine."""
import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from aisdk.adapters.anthropic import (
    AnthropicProvider, HttpResponse, StreamingResponse, TransportError, UrllibTransport,
)
from aisdk.contract import (
    CacheConfig, Message, ModelRequest, TextPart, ToolCallPart, ToolResultPart, ToolSpec,
)
from aisdk.contract.errors import (
    AuthError, ConfigError, InvalidRequestError, ModelTimeoutError, RateLimitError, ServerError,
)
from aisdk.core import Agent, function_tool
from aisdk.core.cache import CacheMiddleware
from aisdk.ports import ModelProvider
from aisdk.testkit import check_model_provider


def run(coro):
    return asyncio.run(coro)


async def collect(stream):
    return [chunk async for chunk in stream]


# --- canned answers ------------------------------------------------------------------------------------------------
def message_json(text="pong", *, tool=None, stop="end_turn", usage=None, extra_blocks=()):
    content = [{"type": "text", "text": text}] if text else []
    if tool:
        content.append({"type": "tool_use", "id": "toolu_1", "name": tool[0], "input": tool[1]})
    content += list(extra_blocks)
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-x", "content": content,
            "stop_reason": stop, "stop_sequence": None, "usage": usage or {"input_tokens": 10, "output_tokens": 5}}


def ok(data):
    return HttpResponse(200, {"content-type": "application/json"}, json.dumps(data).encode())


def failure(status, message="went wrong", headers=None, kind="error"):
    body = json.dumps({"type": "error", "error": {"type": kind, "message": message}}).encode()
    return HttpResponse(status, headers or {}, body)


def sse_bytes(events):
    return b"".join(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode() for name, data in events)


def text_events(pieces, *, usage=None):
    events = [("message_start", {"type": "message_start", "message": {"id": "msg_1", "model": "claude-x",
                                                                       "usage": usage or {"input_tokens": 25, "output_tokens": 1}}}),
              ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
              ("ping", {"type": "ping"})]
    events += [("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": p}})
               for p in pieces]
    events += [("content_block_stop", {"type": "content_block_stop", "index": 0}),
               ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 15}}),
               ("message_stop", {"type": "message_stop"})]
    return events


def tool_events():
    delta = lambda i, d: ("content_block_delta", {"type": "content_block_delta", "index": i, "delta": d})  # noqa: E731
    return [
        ("message_start", {"type": "message_start", "message": {"id": "msg_2", "usage": {
            "input_tokens": 40, "cache_read_input_tokens": 100, "output_tokens": 1}}}),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        delta(0, {"type": "text_delta", "text": "Let me look"}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("content_block_start", {"type": "content_block_start", "index": 1,
                                 "content_block": {"type": "tool_use", "id": "toolu_1", "name": "search", "input": {}}}),
        delta(1, {"type": "input_json_delta", "partial_json": '{"q"'}),
        delta(1, {"type": "input_json_delta", "partial_json": ': "x"}'}),
        ("content_block_stop", {"type": "content_block_stop", "index": 1}),
        ("content_block_start", {"type": "content_block_start", "index": 2,
                                 "content_block": {"type": "tool_use", "id": "toolu_2", "name": "fetch", "input": {}}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 2}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 30}}),
        ("message_stop", {"type": "message_stop"}),
    ]


def pieces(data: bytes, size: int):
    return [data[i:i + size] for i in range(0, len(data), size)]


class FakeTransport:
    """Gives the answers it was given, in order, and keeps what it was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent = []

    def _next(self, url, headers, body, timeout):
        self.sent.append({"url": url, "headers": dict(headers), "body": json.loads(body), "timeout": timeout})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def post(self, url, headers, body, timeout):
        return self._next(url, headers, body, timeout)

    async def open_stream(self, url, headers, body, timeout):
        reply = self._next(url, headers, body, timeout)
        if isinstance(reply, HttpResponse):
            reply = StreamingResponse(reply.status, reply.headers, self._one(reply.body))
        return reply

    @staticmethod
    async def _one(body):
        yield body


def streaming(events, size=7):
    async def chunks():
        for piece in pieces(sse_bytes(events), size):
            yield piece
    return StreamingResponse(200, {}, chunks())


def provider(*replies, **kwargs):
    transport = FakeTransport(*replies)
    return AnthropicProvider("test-key", transport=transport, **kwargs), transport


def request(model="anthropic/claude-x", **kwargs):
    return ModelRequest(model=model, messages=kwargs.pop("messages", (Message.user("ping"),)), **kwargs)


# --- the request ---------------------------------------------------------------------------------------------------
def test_a_request_becomes_the_body_the_messages_api_expects():
    marked = TextPart(text="be brief", cache_breakpoint=True)
    req = ModelRequest(
        model="anthropic/claude-x", max_tokens=500, temperature=0.2, system=(TextPart(text="you help"), marked),
        tools=(ToolSpec(name="search", description="Search", input_schema={"type": "object", "properties": {}}),
               ToolSpec(name="fetch", input_schema={"type": "object"}, cache_breakpoint=True)),
        messages=(
            Message.user("find x"),
            Message(role="assistant", content=(TextPart(text="looking"), ToolCallPart(id="t1", name="search", arguments={"q": "x"}))),
            Message(role="user", content=(ToolResultPart(call_id="t1", content="boom", is_error=True, cache_breakpoint=True),)),
        ),
        extra={"metadata": {"user_id": "u1"}, "max_tokens": 999},
    )
    p, transport = provider(ok(message_json()))
    run(p.complete(req))
    sent = transport.sent[0]
    assert sent["url"] == "https://api.anthropic.com/v1/messages"
    assert sent["headers"]["x-api-key"] == "test-key" and sent["headers"]["anthropic-version"] == "2023-06-01"
    assert sent["headers"]["content-type"] == "application/json" and "anthropic-beta" not in sent["headers"]
    mark = {"type": "ephemeral"}
    assert sent["body"] == {
        "model": "claude-x", "max_tokens": 500, "temperature": 0.2,
        "system": [{"type": "text", "text": "you help"}, {"type": "text", "text": "be brief", "cache_control": mark}],
        "tools": [{"name": "search", "description": "Search", "input_schema": {"type": "object", "properties": {}}},
                  {"name": "fetch", "input_schema": {"type": "object"}, "cache_control": mark}],
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "find x"}]},
            {"role": "assistant", "content": [{"type": "text", "text": "looking"},
                                              {"type": "tool_use", "id": "t1", "name": "search", "input": {"q": "x"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "boom", "is_error": True,
                                          "cache_control": mark}]},
        ],
        "metadata": {"user_id": "u1"},
    }, "the extra max_tokens did not override the real one"


def test_the_one_hour_lifetime_is_sent_and_the_five_minute_one_is_the_default():
    one_hour = request(messages=(Message(role="user", content=(TextPart(text="x", cache_breakpoint=True),)),), cache_ttl="1h")
    five = request(messages=(Message(role="user", content=(TextPart(text="x", cache_breakpoint=True),)),), cache_ttl="5m")
    p, transport = provider(ok(message_json()), ok(message_json()))
    run(p.complete(one_hour))
    run(p.complete(five))
    assert transport.sent[0]["body"]["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert transport.sent[1]["body"]["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}


def test_what_the_provider_cannot_take_is_left_out_empty_text_and_messages_with_nothing_in_them():
    req = request(messages=(Message(role="user", content=(TextPart(text="hi"), TextPart(text=""))),
                            Message(role="assistant", content=()),
                            Message(role="user", content=(TextPart(text=""),))))
    p, transport = provider(ok(message_json()))
    run(p.complete(req))
    body = transport.sent[0]["body"]
    assert body["messages"] == [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]
    assert "system" not in body and "tools" not in body and "temperature" not in body and "stream" not in body


def test_the_beta_names_become_a_header_and_a_stream_request_says_stream():
    p, transport = provider(streaming(text_events(["a"])), beta=["feature-one", "feature-two"])
    run(collect(p.stream(request())))
    assert transport.sent[0]["headers"]["anthropic-beta"] == "feature-one,feature-two"
    assert transport.sent[0]["body"]["stream"] is True


def test_a_provider_needs_a_key_from_an_argument_or_from_the_environment(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        AnthropicProvider()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    transport = FakeTransport(ok(message_json()))
    run(AnthropicProvider(transport=transport).complete(request()))
    assert transport.sent[0]["headers"]["x-api-key"] == "from-env"
    assert AnthropicProvider("k").provider_id == "anthropic"


def test_the_base_url_can_be_changed():
    transport = FakeTransport(ok(message_json()))
    run(AnthropicProvider("k", base_url="https://gateway.example/", transport=transport).complete(request()))
    assert transport.sent[0]["url"] == "https://gateway.example/v1/messages"


# --- the answer ----------------------------------------------------------------------------------------------------
def test_an_answer_with_text_and_a_tool_call_becomes_a_response_with_normalized_usage():
    data = message_json("Let me look", tool=("search", {"q": "x"}), stop="tool_use", extra_blocks=[{"type": "thinking", "thinking": "hm"}],
                        usage={"input_tokens": 50, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 200, "output_tokens": 30})
    p, _ = provider(ok(data))
    response = run(p.complete(request()))
    assert response.text == "Let me look" and response.stop_reason == "tool_use"
    assert [(c.id, c.name, c.arguments) for c in response.tool_calls] == [("toolu_1", "search", {"q": "x"})]
    assert len(response.content) == 2, "the thinking block was skipped"
    assert (response.usage.input_tokens, response.usage.cache_read_tokens, response.usage.cache_write_tokens,
            response.usage.output_tokens) == (1250, 1000, 200, 30)
    assert response.model == "anthropic/claude-x" and response.raw_id == "msg_1"


@pytest.mark.parametrize("given,expected", [("end_turn", "end_turn"), ("tool_use", "tool_use"), ("max_tokens", "max_tokens"),
                                            ("stop_sequence", "other"), ("refusal", "other"), (None, "other")])
def test_the_stop_reasons_of_anthropic_map_to_the_ones_of_the_contract(given, expected):
    p, _ = provider(ok(message_json("x", stop=given)))
    assert run(p.complete(request())).stop_reason == expected


def test_an_answer_with_a_shape_the_adapter_does_not_understand_is_a_server_error():
    p, _ = provider(ok({"content": [{"type": "tool_use", "name": "no id"}]}), HttpResponse(200, {}, b"not json"),
                    HttpResponse(200, {}, b"[1, 2]"))
    for _ in range(3):
        with pytest.raises(ServerError):
            run(p.complete(request()))


# --- streaming -----------------------------------------------------------------------------------------------------
def test_a_stream_gives_text_pieces_and_then_one_done_chunk_with_the_whole_answer():
    p, _ = provider(streaming(text_events(["Hel", "lo ", "there"]), size=5))
    chunks = run(collect(p.stream(request())))
    assert [c.type for c in chunks] == ["text_delta"] * 3 + ["done"]
    assert [c.text for c in chunks[:3]] == ["Hel", "lo ", "there"]
    final = chunks[-1].response
    assert final.text == "Hello there" and final.stop_reason == "end_turn" and final.raw_id == "msg_1"
    assert (final.usage.input_tokens, final.usage.output_tokens) == (25, 15), "output tokens come from the last message_delta"


@pytest.mark.parametrize("size", [1, 3, 11, 64, 100000])
def test_the_stream_is_the_same_wherever_the_network_cuts_it(size):
    p, _ = provider(streaming(tool_events(), size=size))
    chunks = run(collect(p.stream(request())))
    assert [c.type for c in chunks] == ["text_delta", "tool_call_delta", "tool_call_delta", "tool_call_delta",
                                        "tool_call_delta", "done"]
    start, first, second, other_start = chunks[1], chunks[2], chunks[3], chunks[4]
    assert (start.index, start.call_id, start.name, start.arguments_delta) == (0, "toolu_1", "search", "")
    assert (first.index, first.arguments_delta) == (0, '{"q"') and second.arguments_delta == ': "x"}'
    assert (other_start.index, other_start.name) == (1, "fetch"), "tool calls are numbered in the order they start"
    final = chunks[-1].response
    assert final.text == "Let me look" and final.stop_reason == "tool_use"
    assert [(c.id, c.name, c.arguments) for c in final.tool_calls] == [("toolu_1", "search", {"q": "x"}), ("toolu_2", "fetch", {})]
    assert (final.usage.input_tokens, final.usage.cache_read_tokens, final.usage.output_tokens) == (140, 100, 30)


def test_a_stream_that_ends_early_is_a_server_error_and_a_stream_error_event_is_mapped():
    early = text_events(["x"])[:-1]
    with pytest.raises(ServerError, match="before the answer was complete"):
        run(collect(provider(streaming(early))[0].stream(request())))
    overloaded = text_events(["x"])[:4] + [("error", {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}})]
    with pytest.raises(ServerError, match="busy"):
        run(collect(provider(streaming(overloaded))[0].stream(request())))
    limited = [("error", {"type": "error", "error": {"type": "rate_limit_error", "message": "slow"}})]
    with pytest.raises(RateLimitError):
        run(collect(provider(streaming(limited))[0].stream(request())))


def test_a_stream_with_a_broken_event_is_a_server_error():
    for events in ([("content_block_start", {"type": "content_block_start"})],):
        with pytest.raises(ServerError, match="shape"):
            run(collect(provider(streaming(events))[0].stream(request())))

    async def broken():
        yield b"event: message_start\ndata: {not json}\n\n"

    with pytest.raises(ServerError, match="not JSON"):
        run(collect(provider(StreamingResponse(200, {}, broken()))[0].stream(request())))


# --- errors --------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("status,error,retryable", [
    (429, RateLimitError, True), (401, AuthError, False), (403, AuthError, False), (400, InvalidRequestError, False),
    (404, InvalidRequestError, False), (413, InvalidRequestError, False), (418, InvalidRequestError, False),
    (500, ServerError, True), (502, ServerError, True), (503, ServerError, True), (529, ServerError, True),
    (408, ServerError, True), (302, ServerError, True),
])
def test_each_http_status_becomes_the_right_error_for_a_whole_answer_and_for_a_stream(status, error, retryable):
    for call in ("complete", "stream"):
        p, _ = provider(failure(status, "details here"))
        with pytest.raises(error) as caught:
            run(p.complete(request()) if call == "complete" else collect(p.stream(request())))
        assert type(caught.value) is error and caught.value.retryable is retryable and caught.value.status == status
        assert "details here" in str(caught.value) and f"{status}" in str(caught.value)


def test_a_rate_limit_carries_the_retry_after_and_a_body_that_is_not_json_still_gives_a_message():
    p, _ = provider(failure(429, headers={"Retry-After": "2.5"}), failure(429), failure(503, headers={"retry-after": "7"}),
                    HttpResponse(500, {}, b"<html>bad gateway</html>"))
    assert run_error(p).retry_after == 2.5
    assert run_error(p).retry_after is None
    assert run_error(p).retry_after == 7.0
    assert "bad gateway" in str(run_error(p))


def run_error(p):
    with pytest.raises(Exception) as caught:
        run(p.complete(request()))
    return caught.value


def test_a_connection_that_fails_is_a_server_error_and_one_that_is_too_slow_is_a_timeout():
    p, _ = provider(TransportError("could not connect: refused"), TransportError("no answer within 1 seconds", timeout=True))
    with pytest.raises(ServerError, match="could not connect"):
        run(p.complete(request()))
    with pytest.raises(ModelTimeoutError):
        run(p.complete(request()))
    p, _ = provider(TransportError("broke", timeout=True))
    with pytest.raises(ModelTimeoutError):
        run(collect(p.stream(request())))


# --- the shared check of the model port, and a whole run ----------------------------------------------------------
def test_the_adapter_passes_the_shared_check_of_the_model_port():
    p, _ = provider(ok(message_json("pong")), ok(message_json("", tool=("search", {"q": "x"}), stop="tool_use")),
                    streaming(text_events(["po", "ng"])))
    assert isinstance(p, ModelProvider)
    run(check_model_provider(p, request(), request(), expected_text="pong", expected_tool="search", expected_args={"q": "x"}))


def test_an_agent_runs_a_tool_through_the_adapter_and_the_cache_marks_reach_the_body():
    @function_tool
    def search(q: str) -> str:
        """Search."""
        return f"found {q}"

    p, transport = provider(ok(message_json("", tool=("search", {"q": "x"}), stop="tool_use")), ok(message_json("all done")))
    agent = Agent(model="anthropic/claude-x", providers=[p], tools=[search], system="be brief",
                  middleware=[CacheMiddleware(CacheConfig(ttl="1h"))])
    result = agent.run_sync("find x")
    assert result.text == "all done" and result.stop == "completed"
    first, second = (s["body"] for s in transport.sent)
    mark = {"type": "ephemeral", "ttl": "1h"}
    assert first["tools"][0]["cache_control"] == mark and first["system"][0]["cache_control"] == mark
    assert first["messages"][0]["content"][0]["cache_control"] == mark
    tail = second["messages"][-1]["content"][0]
    assert tail["type"] == "tool_result" and tail["tool_use_id"] == "toolu_1" and tail["content"] == "found x"
    assert tail["cache_control"] == mark


# --- the real transport, against a server on this machine ----------------------------------------------------------
class Local(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, behaviours):
        super().__init__(("127.0.0.1", 0), LocalHandler)
        self.behaviours = list(behaviours)
        self.seen = []

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}"

    def handle_error(self, request, client_address):
        pass  # a client that gave up (a timeout test) makes the write fail: that is expected, not worth a traceback


class LocalHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, json.loads(body)))
        self.server.behaviours.pop(0)(self)


def reply_json(data, status=200, headers=()):
    def behave(handler):
        body = json.dumps(data).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        for key, value in headers:
            handler.send_header(key, value)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    return behave


def reply_sse(events, pause=0.0):
    def behave(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.end_headers()
        for name, data in events:
            handler.wfile.write(sse_bytes([(name, data)]))
            handler.wfile.flush()
            time.sleep(pause)
    return behave


def reply_slowly(seconds):
    def behave(handler):
        time.sleep(seconds)
        reply_json(message_json())(handler)
    return behave


@pytest.fixture
def local():
    servers = []

    def start(*behaviours):
        server = Local(behaviours)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def real(server, **kwargs):
    return AnthropicProvider("real-key", base_url=server.url, transport=UrllibTransport(use_env_proxy=False), **kwargs)


def test_the_real_transport_sends_the_request_and_reads_the_answer(local):
    server = local(reply_json(message_json("over http")))
    response = run(real(server).complete(request()))
    assert response.text == "over http"
    path, headers, body = server.seen[0]
    assert path == "/v1/messages" and headers["x-api-key"] == "real-key" and body["model"] == "claude-x"


def test_the_real_transport_streams_events_as_they_arrive(local):
    server = local(reply_sse(text_events(["one ", "two"]), pause=0.02))

    async def main():
        arrived = []
        started = time.monotonic()
        async for chunk in real(server).stream(request()):
            arrived.append((chunk.type, time.monotonic() - started))
        return arrived

    arrived = run(main())
    assert [kind for kind, _ in arrived] == ["text_delta", "text_delta", "done"]
    assert arrived[0][1] < arrived[-1][1], "the first piece came before the last"


def test_the_real_transport_maps_an_http_error_with_its_retry_after(local):
    server = local(reply_json({"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}}, 429,
                              [("Retry-After", "3")]))
    with pytest.raises(RateLimitError, match="slow down") as caught:
        run(real(server).complete(request()))
    assert caught.value.retry_after == 3.0


def test_the_real_transport_maps_a_refused_connection_and_a_slow_server(local):
    closed = AnthropicProvider("k", base_url="http://127.0.0.1:1", transport=UrllibTransport(use_env_proxy=False))
    with pytest.raises(ServerError, match="could not connect"):
        run(closed.complete(request()))
    server = local(reply_slowly(1.0))
    with pytest.raises(ModelTimeoutError):
        run(real(server, timeout_s=0.2).complete(request()))
