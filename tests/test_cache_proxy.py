"""The experiment proxy, offline against a fake upstream: what it adds to a request, that it passes streams and errors through
unchanged, and what it records about each call (and that it records no header)."""
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import cache_proxy as cp  # noqa: E402

SSE = [
    'event: message_start\n',
    'data: {"type":"message_start","message":{"id":"msg_1","model":"deepseek/x","usage":{"input_tokens":0},"provider":"DeepInfra"}}\n',
    '\n',
    'event: content_block_delta\n',
    'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"hi"}}\n',
    '\n',
    'event: message_delta\n',
    'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"input_tokens":120,"cache_read_input_tokens":11000,'
    '"cache_creation_input_tokens":null,"output_tokens":7,"cost":0.00012}}\n',
    '\n',
    'event: message_stop\n',
    'data: {"type":"message_stop"}\n',
    '\n',
]


class Upstream:
    """A fake OpenRouter: keeps what it received, answers a stream, a JSON body, or an error, by the request."""

    def __init__(self):
        self.seen: list[dict] = []
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.loads(raw) if raw else {}
                upstream.seen.append({"path": self.path, "body": body, "headers": dict(self.headers)})
                if body.get("model") == "broken":
                    payload = b'{"error":{"message":"no such host"}}'
                    self.send_response(404)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                elif body.get("stream"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for line in SSE:
                        self.wfile.write(line.encode())
                        self.wfile.flush()
                else:
                    payload = json.dumps({"id": "msg_2", "provider": "Sail Research", "model": "deepseek/x",
                                          "usage": {"input_tokens": 50, "cache_read_input_tokens": 0, "output_tokens": 3,
                                                    "cost": 0.00001}}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/api"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def upstream():
    fake = Upstream()
    yield fake
    fake.close()


BODY = {"model": "deepseek/x", "max_tokens": 10, "system": [{"type": "text", "text": "You are a coding agent. cwd: /tmp/a"}],
        "tools": [{"name": "Read", "input_schema": {"type": "object"}}], "messages": [{"role": "user", "content": "hi"}]}


def post(base, body, path="/v1/messages?beta=true"):
    request = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer placeholder-token",
                                              "anthropic-version": "2023-06-01"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=10) as answer:
        return answer.status, answer.headers.get("Content-Type"), answer.read()


# ---------------------------------------------------------------- rewrite


def test_mode_none_changes_nothing_key_adds_the_cache_key_and_pin_adds_the_host_too():
    assert cp.rewrite(BODY, "none", "k", "h") == BODY
    keyed = cp.rewrite(BODY, "key", "run-1")
    assert keyed == {**BODY, "prompt_cache_key": "run-1"} and "provider" not in keyed
    pinned = cp.rewrite({**BODY, "provider": {"sort": "price"}}, "pin", "run-1", "deepinfra/fp8")
    assert pinned["provider"] == {"sort": "price", "only": ["deepinfra/fp8"], "allow_fallbacks": False}
    assert pinned["prompt_cache_key"] == "run-1" and pinned["messages"] == BODY["messages"] and pinned["tools"] == BODY["tools"]
    assert "prompt_cache_key" not in BODY, "the original body is not changed"


def test_bad_modes_are_refused():
    with pytest.raises(ValueError):
        cp.rewrite(BODY, "sticky")
    with pytest.raises(ValueError):
        cp.rewrite(BODY, "pin", "k")
    with pytest.raises(ValueError):
        cp.Proxy("pin", key="k")


# ---------------------------------------------------------------- forwarding


def test_a_stream_passes_through_unchanged_and_the_call_is_recorded_with_its_host_usage_and_cost(upstream):
    with cp.Proxy("pin", key="run-7", pin="deepinfra/fp8", upstream=upstream.url) as proxy:
        status, kind, data = post(proxy.base_url, {**BODY, "stream": True})
        calls = proxy.records()
        first_system = proxy.first_system
    assert status == 200 and kind == "text/event-stream" and data.decode() == "".join(cp_line for cp_line in SSE)
    sent = upstream.seen[0]
    assert sent["path"] == "/api/v1/messages?beta=true"
    assert sent["body"]["provider"] == {"only": ["deepinfra/fp8"], "allow_fallbacks": False} and sent["body"]["prompt_cache_key"] == "run-7"
    assert sent["headers"]["Authorization"] == "Bearer placeholder-token" and sent["headers"]["Accept-Encoding"] == "identity"
    (call,) = calls
    assert (call["host"], call["model"], call["input"], call["cache_read"], call["cache_write"], call["output"], call["cost"]) == \
        ("DeepInfra", "deepseek/x", 120, 11000, 0, 7, 0.00012)
    assert call["stream"] and call["status"] == 200 and call["sent_key"] and call["sent_pin"] and call["messages"] == 1
    assert 0 <= call["ttfb"] <= call["seconds"] and call["path"] == "/v1/messages"
    assert call["tools_hash"] == cp.digest(BODY["tools"]) and call["system_hash"] == cp.digest(BODY["system"])
    assert call["system_chars"] == len("You are a coding agent. cwd: /tmp/a") and first_system.endswith("cwd: /tmp/a")


def test_a_plain_answer_is_passed_and_read_from_its_body(upstream):
    with cp.Proxy("none", upstream=upstream.url) as proxy:
        status, kind, data = post(proxy.base_url, BODY)
        (call,) = proxy.records()
    assert status == 200 and json.loads(data)["provider"] == "Sail Research"
    assert upstream.seen[0]["body"] == BODY, "mode none sends the body as the agent wrote it"
    assert (call["host"], call["input"], call["output"], call["cost"], call["stream"]) == ("Sail Research", 50, 3, 0.00001, False)
    assert not call["sent_key"] and not call["sent_pin"]


def test_an_error_keeps_its_status_and_body(upstream):
    with cp.Proxy("key", key="k", upstream=upstream.url) as proxy:
        with pytest.raises(urllib.error.HTTPError) as failed:
            post(proxy.base_url, {**BODY, "model": "broken"})
        (call,) = proxy.records()
    assert failed.value.code == 404 and b"no such host" in failed.value.read()
    assert call["status"] == 404 and call["host"] is None and call["cost"] is None


def test_other_paths_are_forwarded_without_rewriting_or_recording(upstream):
    with cp.Proxy("pin", key="k", pin="h", upstream=upstream.url) as proxy:
        post(proxy.base_url, {"model": "deepseek/x", "messages": []}, path="/v1/messages/count_tokens")
        assert proxy.records() == []
    assert "provider" not in upstream.seen[0]["body"] and "prompt_cache_key" not in upstream.seen[0]["body"]


def test_no_header_or_key_is_kept_in_the_records(upstream):
    with cp.Proxy("key", key="k", upstream=upstream.url) as proxy:
        post(proxy.base_url, {**BODY, "stream": True})
        text = json.dumps(proxy.records())
    assert "placeholder-token" not in text and "Authorization" not in text and "anthropic-version" not in text


def test_an_unreachable_upstream_is_a_502_with_an_error_body():
    with cp.Proxy("none", upstream="http://127.0.0.1:9/api", timeout=2) as proxy:
        with pytest.raises(urllib.error.HTTPError) as failed:
            post(proxy.base_url, BODY)
        (call,) = proxy.records()
    assert failed.value.code == 502 and json.loads(failed.value.read())["error"]["type"] == "proxy_error"
    assert call["status"] == 502


def test_it_listens_on_the_loopback_only():
    with cp.Proxy("none") as proxy:
        assert proxy._server.server_address[0] == "127.0.0.1" and proxy.base_url.startswith("http://127.0.0.1:")
