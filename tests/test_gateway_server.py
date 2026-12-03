"""The gateway server against a fake upstream: rewriting, pass-through of streams and errors, the ledger, the key, the budget."""
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from aisdk.config_loader import gateway_config_from_dict
from aisdk.gateway import Gateway

ANTHROPIC_SSE = [
    "event: message_start\n",
    'data: {"type":"message_start","message":{"id":"m1","model":"deepseek/x","usage":{"input_tokens":0},"provider":"HOST"}}\n',
    "\n",
    'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"hi"}}\n',
    "\n",
    'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"input_tokens":200,"cache_read_input_tokens":11000,'
    '"output_tokens":9,"cost":COST}}\n',
    "\n",
    'data: {"type":"message_stop"}\n',
    "\n",
]
OPENAI_SSE = [
    'data: {"id":"c1","provider":"HOST","model":"deepseek/x","choices":[{"delta":{"content":"hi"}}]}\n', "\n",
    'data: {"id":"c1","provider":"HOST","choices":[],"usage":{"prompt_tokens":5000,"completion_tokens":7,"cost":COST,'
    '"prompt_tokens_details":{"cached_tokens":4800}}}\n', "\n", "data: [DONE]\n", "\n",
]


class Upstream:
    """A fake OpenRouter. ``host`` and ``cost`` set what the next answers say; ``status`` makes them fail."""

    def __init__(self):
        self.seen: list[dict] = []
        self.host, self.cost, self.status = "DeepInfra", 0.0002, 200
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def do_GET(self):  # noqa: N802
                upstream.seen.append({"path": self.path, "body": None, "headers": dict(self.headers)})
                payload = b'{"data": []}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                upstream.seen.append({"path": self.path, "body": body, "headers": dict(self.headers)})
                if upstream.status != 200:
                    payload = b'{"error": {"message": "upstream says no"}}'
                    self.send_response(upstream.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                lines = ANTHROPIC_SSE if self.path.startswith("/api/v1/messages") else OPENAI_SSE
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for line in lines:
                    self.wfile.write(line.replace("HOST", upstream.host).replace("COST", str(upstream.cost)).encode())
                    self.wfile.flush()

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


def gateway(upstream, tmp_path, environ=None, **extra):
    config = gateway_config_from_dict({"listen": "127.0.0.1:0", "upstream": upstream.url, "ledger": str(tmp_path / "ledger.jsonl"),
                                       "routes": [{"match": "deepseek/", "hosts": ["deepinfra/fp8", "sail-research/fp4/us"]}],
                                       **extra})
    lines: list[str] = []
    return Gateway(config, environ=environ or {}, log=lines.append), lines


def post(base, path, body, headers=None):
    request = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **(headers or {"Authorization": "Bearer client-token"})})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as answer:
        return answer.status, answer.read()


def ledger(tmp_path):
    return [json.loads(line) for line in (tmp_path / "ledger.jsonl").read_text().splitlines()]


CLAUDE_CODE = {"model": "deepseek/deepseek-v4.1-flash-1017", "stream": True, "max_tokens": 64, "system": "be brief",
               "messages": [{"role": "user", "content": "hi"}], "metadata": {"user_id": "session-1"}}


def test_an_anthropic_stream_is_routed_passed_through_unchanged_and_written_to_the_ledger(upstream, tmp_path):
    gw, log = gateway(upstream, tmp_path)
    with gw:
        status, data = post(gw.base_url, "/v1/messages?beta=true", CLAUDE_CODE)
    assert status == 200 and data.decode() == "".join(ANTHROPIC_SSE).replace("HOST", "DeepInfra").replace("COST", "0.0002")
    sent = upstream.seen[0]
    assert sent["path"] == "/api/v1/messages?beta=true"
    assert sent["body"]["provider"] == {"order": ["deepinfra/fp8", "sail-research/fp4/us"], "allow_fallbacks": False,
                                        "only": ["deepinfra/fp8", "sail-research/fp4/us"]}
    assert {k: v for k, v in sent["body"].items() if k != "provider"} == CLAUDE_CODE, "nothing else changed (DeepSeek needs no marks)"
    assert sent["headers"]["Authorization"] == "Bearer client-token", "without a key of its own, the caller's is passed on"
    (line,) = ledger(tmp_path)
    assert (line["wire"], line["path"], line["model"], line["route"], line["host"], line["status"], line["stream"]) == \
        ("anthropic", "/v1/messages", "deepseek/x", "deepseek/", "DeepInfra", 200, True)
    assert (line["input_tokens"], line["cache_read_tokens"], line["output_tokens"], line["cost_usd"]) == (11200, 11000, 9, 0.0002)
    assert log and "DeepInfra" in log[0] and gw.ledger.spent == pytest.approx(0.0002)


def test_an_openai_stream_from_opencode_is_read_too(upstream, tmp_path):
    gw, _ = gateway(upstream, tmp_path)
    with gw:
        status, data = post(gw.base_url, "/v1/chat/completions", {"model": "deepseek/x", "stream": True,
                                                                   "messages": [{"role": "user", "content": "hi"}]})
    assert status == 200 and data.decode().endswith("data: [DONE]\n\n")
    assert upstream.seen[0]["body"]["provider"]["order"][0] == "deepinfra/fp8"
    (line,) = ledger(tmp_path)
    assert (line["wire"], line["input_tokens"], line["cache_read_tokens"], line["output_tokens"]) == ("openai", 5000, 4800, 7)


def test_claude_gets_cache_marks_when_the_harness_sends_none(upstream, tmp_path):
    gw, _ = gateway(upstream, tmp_path)
    with gw:
        post(gw.base_url, "/v1/messages", {**CLAUDE_CODE, "model": "anthropic/claude-haiku-5.5"})
    body = upstream.seen[0]["body"]
    assert body["system"] == [{"type": "text", "text": "be brief", "cache_control": {"type": "ephemeral"}}]
    assert body["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"} and "provider" not in body
    assert ledger(tmp_path)[0]["marks_added"] == 2


def test_the_gateway_key_replaces_the_caller_s_and_never_reaches_the_ledger_or_log(upstream, tmp_path):
    secret = "sk-or-v1-" + "k" * 40
    gw, log = gateway(upstream, tmp_path, environ={"OPENROUTERKEY1": secret})
    with gw:
        assert gw.has_key
        post(gw.base_url, "/v1/messages", CLAUDE_CODE, headers={"x-api-key": "client", "Authorization": "Bearer client"})
    headers = upstream.seen[0]["headers"]
    assert headers["Authorization"] == f"Bearer {secret}" and "x-api-key" not in {k.lower() for k in headers}
    assert secret not in (tmp_path / "ledger.jsonl").read_text() and not any(secret in line for line in log)


def test_an_x_api_key_alone_becomes_a_bearer_token(upstream, tmp_path):
    gw, _ = gateway(upstream, tmp_path)
    with gw:
        post(gw.base_url, "/v1/messages", CLAUDE_CODE, headers={"x-api-key": "client-key"})
    assert upstream.seen[0]["headers"]["Authorization"] == "Bearer client-key"


def test_an_upstream_error_keeps_its_status_and_body_and_is_written_down(upstream, tmp_path):
    upstream.status = 404
    gw, _ = gateway(upstream, tmp_path)
    with gw:
        with pytest.raises(urllib.error.HTTPError) as failed:
            post(gw.base_url, "/v1/messages", CLAUDE_CODE)
    assert failed.value.code == 404 and b"upstream says no" in failed.value.read()
    (line,) = ledger(tmp_path)
    assert line["status"] == 404 and line["cost_usd"] is None and line["host"] is None


def test_once_the_budget_is_spent_calls_are_refused_in_the_harness_s_format_without_calling_upstream(upstream, tmp_path):
    upstream.cost = 0.6
    gw, log = gateway(upstream, tmp_path, max_usd=1.0)
    with gw:
        post(gw.base_url, "/v1/messages", CLAUDE_CODE)
        post(gw.base_url, "/v1/messages", CLAUDE_CODE)  # 1.2 spent now
        with pytest.raises(urllib.error.HTTPError) as anthropic:
            post(gw.base_url, "/v1/messages", CLAUDE_CODE)
        with pytest.raises(urllib.error.HTTPError) as openai:
            post(gw.base_url, "/v1/chat/completions", {"model": "deepseek/x", "messages": []})
    assert len(upstream.seen) == 2
    assert anthropic.value.code == 402 and json.loads(anthropic.value.read())["error"]["type"] == "budget_exceeded"
    assert openai.value.code == 402 and json.loads(openai.value.read())["error"]["code"] == "budget_exceeded"
    lines = ledger(tmp_path)
    assert [line["refused"] for line in lines] == [None, None, "budget", "budget"] and any("budget" in line for line in log)


def test_the_budget_counts_the_ledger_written_before_a_restart(upstream, tmp_path):
    upstream.cost = 0.6
    first, _ = gateway(upstream, tmp_path, max_usd=1.0)
    with first:
        post(first.base_url, "/v1/messages", CLAUDE_CODE)
        post(first.base_url, "/v1/messages", CLAUDE_CODE)
    again, _ = gateway(upstream, tmp_path, max_usd=1.0)
    assert again.ledger.spent == pytest.approx(1.2)
    with again:
        with pytest.raises(urllib.error.HTTPError) as refused:
            post(again.base_url, "/v1/messages", CLAUDE_CODE)
    assert refused.value.code == 402 and len(upstream.seen) == 2


def test_a_change_of_host_within_a_session_is_written_down_and_logged(upstream, tmp_path):
    gw, log = gateway(upstream, tmp_path)
    with gw:
        post(gw.base_url, "/v1/messages", CLAUDE_CODE)
        upstream.host = "Sail Research"
        post(gw.base_url, "/v1/messages", CLAUDE_CODE)
    first, second = ledger(tmp_path)
    assert first["previous_host"] is None and second["previous_host"] == "DeepInfra" and second["host"] == "Sail Research"
    assert "HOST CHANGED" in log[-1]


def test_other_paths_pass_through_and_are_not_written_down(upstream, tmp_path):
    gw, _ = gateway(upstream, tmp_path)
    with gw:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(gw.base_url + "/v1/models", timeout=10) as answer:
            assert answer.status == 200 and json.loads(answer.read()) == {"data": []}
    assert upstream.seen[0]["path"] == "/api/v1/models" and not (tmp_path / "ledger.jsonl").exists()


def test_an_unreachable_upstream_is_a_502_in_the_ledger(tmp_path):
    config = gateway_config_from_dict({"listen": "127.0.0.1:0", "upstream": "http://127.0.0.1:9/api", "timeout_s": 2,
                                       "ledger": str(tmp_path / "ledger.jsonl")})
    with Gateway(config, environ={}) as gw:
        with pytest.raises(urllib.error.HTTPError) as failed:
            post(gw.base_url, "/v1/messages", CLAUDE_CODE)
    assert failed.value.code == 502 and "aisdk gateway" in json.loads(failed.value.read())["error"]["message"]
    assert ledger(tmp_path)[0]["status"] == 502


def test_it_listens_where_configured(upstream, tmp_path):
    gw, _ = gateway(upstream, tmp_path)
    with gw:
        assert gw._server.server_address[0] == "127.0.0.1" and gw.base_url == f"http://127.0.0.1:{gw.port}"
