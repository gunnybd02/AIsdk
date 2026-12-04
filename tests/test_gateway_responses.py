"""The gateway speaks OpenAI's Responses API (what Codex uses) as fully as the other two: the route pins the host and adds its
fields, the cache key is sent when the gateway is set to send it, the answer's tokens, cache reads, cost and host reach the
ledger whether it streams or not, and the agent and the session of each call are known."""
import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from aisdk.config_loader import gateway_config_from_dict
from aisdk.contract import GatewayCacheConfig, GatewayRoute
from aisdk.core import gateway as gw
from aisdk.core.cache.capabilities import load_rules
from aisdk.gateway import Gateway

LUNA = GatewayRoute(match="gpt-6-luna", hosts=("openai/flex",), body={"reasoning": {"effort": "low"}})
CODEX_BODY = {"model": "openai/gpt-6-luna", "instructions": "You are Codex, a coding agent.\nWork in the repository.",
              "input": [{"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "Sandbox: on."}]},
                        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "fix the test"}]}],
              "stream": True}
USAGE = {"input_tokens": 9000, "input_tokens_details": {"cached_tokens": 8192}, "output_tokens": 120, "cost": 0.000123}


def test_a_responses_request_gets_the_route_s_hosts_and_fields_and_the_cache_key_but_no_marks():
    out, marks = gw.rewrite(CODEX_BODY, "responses", LUNA, GatewayCacheConfig(key=True), load_rules(), "conv-1")
    assert out["provider"] == {"order": ["openai/flex"], "allow_fallbacks": False, "only": ["openai/flex"]}
    assert out["reasoning"] == {"effort": "low"} and out["prompt_cache_key"] == "conv-1" and marks == 0
    assert '"cache_control"' not in json.dumps(out)
    own = {**CODEX_BODY, "prompt_cache_key": "codex-own", "reasoning": {"effort": "high"}}
    kept, _ = gw.rewrite(own, "responses", LUNA, GatewayCacheConfig(key=True), load_rules(), "conv-1")
    assert "prompt_cache_key" not in gw.rewrite(CODEX_BODY, "responses", LUNA, GatewayCacheConfig(), load_rules(), "c")[0]
    assert kept["prompt_cache_key"] == "codex-own" and kept["reasoning"] == {"effort": "high"}, "what the harness sent is kept"
    assert gw.rewrite(CODEX_BODY, "other", LUNA, GatewayCacheConfig(), load_rules(), "x")[0] == CODEX_BODY


def test_the_agent_is_named_from_the_instructions_and_the_system_items_of_the_input():
    text = gw.system_text(CODEX_BODY, "responses")
    assert text == "You are Codex, a coding agent.\nWork in the repository.\nSandbox: on."
    digest, label = gw.agent_of(CODEX_BODY, "responses")
    assert len(digest) == 12 and label == "You are Codex, a coding agent."
    assert gw.agent_of({"model": "m", "input": "just text"}, "responses") == (None, None)


def test_the_session_comes_from_codex_s_header_or_the_request_s_own_cache_key():
    assert gw.session_of(CODEX_BODY, {"session_id": "conv-9"}) == "conv-9"
    assert gw.session_of({**CODEX_BODY, "prompt_cache_key": "pk-3"}, {}) == "pk-3"
    assert gw.session_of(CODEX_BODY, {}) is None


def test_a_streamed_answer_s_usage_cost_and_host_come_from_response_completed():
    reader = gw.AnswerReader("responses")
    events = [{"type": "response.created", "response": {"model": "openai/gpt-6-luna", "provider": "OpenAI"}},
              {"type": "response.output_text.delta", "delta": "Fixed."},
              {"type": "response.completed", "response": {"model": "openai/gpt-6-luna", "usage": USAGE}}]
    for event in events:
        reader.line(f"data: {json.dumps(event)}".encode())
    seen = reader.seen
    assert (seen.host, seen.model, seen.input_tokens, seen.cache_read_tokens, seen.output_tokens, seen.cost_usd) == (
        "OpenAI", "openai/gpt-6-luna", 9000, 8192, 120, 0.000123)
    whole = gw.AnswerReader("responses")
    whole.body(json.dumps({"model": "openai/gpt-6-luna", "provider": "OpenAI", "usage": USAGE}).encode())
    assert (whole.seen.input_tokens, whole.seen.cache_read_tokens, whole.seen.cost_usd) == (9000, 8192, 0.000123)


def test_an_answer_that_names_no_host_is_known_by_its_service_tier():
    stream = gw.AnswerReader("responses")
    for event in ({"type": "response.created", "response": {"model": "openai/gpt-6-luna", "service_tier": "flex"}},
                  {"type": "response.completed", "response": {"model": "openai/gpt-6-luna", "service_tier": "flex", "usage": USAGE}}):
        stream.line(f"data: {json.dumps(event)}".encode())
    assert stream.seen.host == "tier:flex"
    whole = gw.AnswerReader("responses")
    whole.body(json.dumps({"model": "openai/gpt-6-luna", "service_tier": "default", "usage": USAGE}).encode())
    assert whole.seen.host == "tier:default"
    named = gw.AnswerReader("responses")
    named.body(json.dumps({"provider": "OpenAI", "service_tier": "flex", "usage": USAGE}).encode())
    assert named.seen.host == "OpenAI", "a named host wins over the tier"


def test_a_spent_budget_is_refused_in_the_openai_error_shape():
    status, body = gw.refusal("responses", 1.0, 1.0)
    assert status == 402 and json.loads(body)["error"]["code"] == "budget_exceeded"


@pytest.fixture
def upstream():
    seen: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            seen.append({"path": self.path, "body": body})
            if body.get("stream"):
                events = [{"type": "response.created", "response": {"model": body["model"], "provider": "OpenAI"}},
                          {"type": "response.completed", "response": {"model": body["model"], "usage": USAGE}}]
                payload = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
                kind = "text/event-stream"
            else:
                payload = json.dumps({"model": body["model"], "provider": "OpenAI", "usage": USAGE}).encode()
                kind = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/api", seen
    server.shutdown()
    server.server_close()


def test_codex_through_the_gateway_is_pinned_cached_and_fully_written_to_the_ledger(tmp_path, upstream):
    url, seen = upstream
    config = gateway_config_from_dict({"listen": "127.0.0.1:0", "upstream": url, "ledger": str(tmp_path / "ledger.jsonl"),
                                       "cache": {"key": True}, "routes": [{"match": "gpt-6-luna", "hosts": ["openai/flex"],
                                                   "body": {"reasoning": {"effort": "low"}}}]})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with Gateway(config, environ={}) as gateway:
        for stream in (True, False):
            request = urllib.request.Request(gateway.base_url + "/v1/responses", method="POST",
                                             headers={"Content-Type": "application/json", "session_id": "conv-42"},
                                             data=json.dumps({**CODEX_BODY, "stream": stream}).encode())
            opener.open(request, timeout=10).read()
    assert [s["path"] for s in seen] == ["/api/v1/responses"] * 2
    sent = seen[0]["body"]
    assert sent["provider"]["only"] == ["openai/flex"] and sent["reasoning"] == {"effort": "low"}
    assert sent["prompt_cache_key"] == "conv-42"
    lines = [json.loads(line) for line in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert len(lines) == 2
    for line in lines:
        assert (line["wire"], line["host"], line["input_tokens"], line["cache_read_tokens"], line["output_tokens"],
                line["cost_usd"]) == ("responses", "OpenAI", 9000, 8192, 120, 0.000123)
        assert line["agent"] == "You are Codex, a coding agent." and line["session"] == gw.session_key("conv-42")
