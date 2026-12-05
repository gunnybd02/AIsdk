"""Observation records: with observe = 1 the gateway writes, for each model call, records in the shape its configuration sets
(a preset, or records declared field by field), for a harness or a workflow tool to keep in its own store. The aisdlc preset
gives rows for AISDLC's pl_usage, pl_spans and act_tool_calls. No prompt, answer, tool argument or header is ever written."""
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from pydantic import ValidationError

from aisdk.config_loader import gateway_config_from_dict
from aisdk.contract import GatewayCall, ObserveOutput, ObserveRecord
from aisdk.core import observe
from aisdk.gateway import Gateway

SECRET = "the-prompt-says-banana"
ARGS = "the-arguments-say-kiwi"

ANTHROPIC = [
    {"type": "message_start", "message": {"id": "msg_A1", "model": "anthropic/claude-x", "provider": "Anthropic", "usage": {}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "tu_1", "name": "Read", "input": {}}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": json.dumps({"p": ARGS})}},
    {"type": "content_block_start", "index": 2, "content_block": {"type": "tool_use", "id": "tu_2", "name": "Bash", "input": {}}},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use"},
     "usage": {"input_tokens": 100, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 50, "output_tokens": 20,
               "cost": 0.002}},
    {"type": "message_stop"},
]
CHAT = [
    {"id": "gen-C1", "model": "deepseek/x", "provider": "DeepInfra", "object": "chat.completion.chunk",
     "choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "read_file", "arguments": ""}}]}}]},
    {"id": "gen-C1", "object": "chat.completion.chunk",
     "choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ARGS}}]}}]},
    {"id": "gen-C1", "object": "chat.completion.chunk", "choices": [{"delta": {}, "finish_reason": "tool_calls"}],
     "usage": {"prompt_tokens": 1000, "completion_tokens": 7, "cost": 0.0005, "prompt_tokens_details": {"cached_tokens": 800}}},
]
RESPONSES = [
    {"type": "response.created", "response": {"id": "resp_R1", "model": "openai/luna", "service_tier": "flex"}},
    {"type": "response.output_item.added", "item": {"type": "function_call", "call_id": "fc_1", "name": "shell", "arguments": ""}},
    {"type": "response.function_call_arguments.delta", "delta": ARGS},
    {"type": "response.output_item.added", "item": {"type": "custom_tool_call", "call_id": "fc_2", "name": "apply_patch"}},
    {"type": "response.completed", "response": {
        "id": "resp_R1", "model": "openai/luna", "service_tier": "flex",
        "output": [{"type": "function_call", "call_id": "fc_1", "name": "shell", "arguments": ARGS},
                   {"type": "custom_tool_call", "call_id": "fc_2", "name": "apply_patch", "input": ARGS}],
        "usage": {"input_tokens": 3000, "output_tokens": 40, "cost": 0.0009, "input_tokens_details": {"cached_tokens": 2500}}}},
]
PATHS = {"anthropic": "/v1/messages", "openai": "/v1/chat/completions", "responses": "/v1/responses"}
EVENTS = {"anthropic": ANTHROPIC, "openai": CHAT, "responses": RESPONSES}


class Upstream:
    """A fake upstream that streams the events of the wire its path names."""

    def __init__(self):
        upstream = self
        self.stream = True
        self.headers: list[dict] = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def do_POST(self):  # noqa: N802
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                upstream.headers.append({k.lower(): v for k, v in self.headers.items()})
                wire = next(w for w, p in PATHS.items() if self.path.endswith(p))
                self.send_response(200)
                if not upstream.stream:  # a whole answer: the last event's answer, as a body
                    body = {"anthropic": {"type": "message", "id": "msg_B", "model": "anthropic/claude-x",
                                          "content": [{"type": "tool_use", "id": "t", "name": "Grep", "input": {"q": ARGS}}],
                                          "usage": {"input_tokens": 5, "output_tokens": 1}},
                            "openai": {"id": "gen-B", "model": "deepseek/x", "usage": {"prompt_tokens": 5, "completion_tokens": 1},
                                       "choices": [{"message": {"tool_calls": [{"id": "c", "function": {"name": "ls",
                                                                                                         "arguments": ARGS}}]}}]},
                            "responses": RESPONSES[-1]["response"]}[wire]
                    payload = json.dumps(body).encode()
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for event in EVENTS[wire]:
                    self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                if wire == "openai":
                    self.wfile.write(b"data: [DONE]\n\n")

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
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


def run(upstream, tmp_path, wires=("anthropic", "openai", "responses"), environ=None, headers=None, **extra):
    config = gateway_config_from_dict({"listen": "127.0.0.1:0", "upstream": upstream.url, "ledger": str(tmp_path / "ledger.jsonl"),
                                       **extra})
    log: list[str] = []
    with Gateway(config, environ=environ or {}, log=log.append) as gateway:
        for wire in wires:
            body = {"model": "m/x", "stream": upstream.stream, "max_tokens": 9,
                    **({"input": SECRET} if wire == "responses" else {"messages": [{"role": "user", "content": SECRET}]})}
            request = urllib.request.Request(gateway.base_url + PATHS[wire], data=json.dumps(body).encode(), method="POST",
                                             headers={"Content-Type": "application/json", "Authorization": "Bearer hdr-secret",
                                                      **((headers or {}).get(wire, {}))})
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as answer:
                answer.read()
    sink = tmp_path / "observe.jsonl"
    return ([json.loads(line) for line in sink.read_text().splitlines()] if sink.exists() else []), log


SINK = {"sink": "SINK"}


def out(tmp_path, **kw):
    return {"observe_output": {"sink": str(tmp_path / "observe.jsonl"), **kw}}


# ---------------------------------------------------------------- the switch


def test_without_observe_or_with_observe_0_nothing_is_written(upstream, tmp_path):
    assert run(upstream, tmp_path, ("openai",))[0] == []
    assert run(upstream, tmp_path, ("openai",), observe=0, **out(tmp_path))[0] == []
    assert not (tmp_path / "observe.jsonl").exists()
    assert gateway_config_from_dict({}).observe is False and gateway_config_from_dict({"observe": 1}).observe is True


def test_the_ledger_keeps_the_answer_id_and_the_tools_asked_for_and_no_argument(upstream, tmp_path):
    run(upstream, tmp_path)
    calls = [json.loads(line) for line in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert [(c["answer_id"], c["tool_calls"]) for c in calls] == [
        ("msg_A1", ["Read", "Bash"]), ("gen-C1", ["read_file"]), ("resp_R1", ["shell", "apply_patch"])]
    assert ARGS not in (tmp_path / "ledger.jsonl").read_text()


def test_whole_answers_give_their_id_and_tools_too(upstream, tmp_path):
    upstream.stream = False
    run(upstream, tmp_path)
    calls = [json.loads(line) for line in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert [(c["answer_id"], c["tool_calls"]) for c in calls] == [
        ("msg_B", ["Grep"]), ("gen-B", ["ls"]), ("resp_R1", ["shell", "apply_patch"])]


def test_a_sink_that_cannot_be_written_is_said_and_the_call_goes_on(upstream, tmp_path):
    (tmp_path / "blocked").write_text("a file, not a folder")
    records, log = run(upstream, tmp_path, ("openai",), observe=1, observe_output={"sink": str(tmp_path / "blocked" / "o.jsonl")})
    assert records == [] and any("observe: cannot write" in line for line in log)
    assert len((tmp_path / "ledger.jsonl").read_text().splitlines()) == 1


# ---------------------------------------------------------------- the aisdlc preset


def test_the_aisdlc_preset_gives_rows_for_pl_usage_pl_spans_and_act_tool_calls(upstream, tmp_path):
    records, _ = run(upstream, tmp_path, observe=1, environ={"AISDLC_SID": "sid-7", "AISDLC_PLAN": "254"},
                     **out(tmp_path, preset="aisdlc", tags={"sid": "${AISDLC_SID}", "plan": "${AISDLC_PLAN}", "service": "codex"}))
    by_table: dict[str, list] = {}
    for r in records:
        by_table.setdefault(r["table"], []).append(r)
    usage = by_table["pl_usage"]
    assert [(u["message_id"], u["token_type"], u["tokens"]) for u in usage] == [
        ("msg_A1", "input", 100), ("msg_A1", "output", 20), ("msg_A1", "cache_write", 50), ("msg_A1", "cache_read", 900),
        ("gen-C1", "input", 200), ("gen-C1", "output", 7), ("gen-C1", "cache_read", 800),
        ("resp_R1", "input", 500), ("resp_R1", "output", 40), ("resp_R1", "cache_read", 2500)]
    assert set(usage[0]) == {"table", "sid", "message_id", "token_type", "tokens", "model", "file", "turn", "at"}
    assert usage[0]["sid"] == "sid-7" and usage[0]["model"] == "anthropic/claude-x" and usage[0]["file"] == "aisdk-gateway"
    assert isinstance(usage[0]["at"], int) and usage[0]["at"] > 1_700_000_000_000, "milliseconds, as AISDLC keeps them"
    spans = by_table["pl_spans"]
    assert [(s["kind"], s["status"], s["name"], s["done"]) for s in spans] == [
        ("llm", "ok", "anthropic/claude-x", 1), ("llm", "ok", "deepseek/x", 1), ("llm", "ok", "openai/luna", 1)]
    assert all(len(s["uid"]) == 32 and int(s["uid"], 16) >= 0 for s in spans) and len({s["uid"] for s in spans}) == 3
    assert spans[1]["attrs"]["host"] == "DeepInfra" and spans[2]["attrs"]["host"] == "tier:flex"
    assert spans[0]["attrs"]["cost_usd"] == 0.002 and spans[0]["attrs"]["plan"] == "254" and spans[0]["attrs"]["message"] == "msg_A1"
    tools = by_table["act_tool_calls"]
    assert [(t["tool"], t["service"], t["plan_id"]) for t in tools] == [
        ("Read", "codex", "254"), ("Bash", "codex", "254"), ("read_file", "codex", "254"),
        ("shell", "codex", "254"), ("apply_patch", "codex", "254")]
    assert len({t["uid"] for t in tools}) == 5
    text = (tmp_path / "observe.jsonl").read_text()
    for secret in (SECRET, ARGS, "hdr-secret"):
        assert secret not in text, secret


def test_a_tag_naming_an_unset_variable_is_empty():
    config = gateway_config_from_dict({"observe_output": {"tags": {"sid": "${NOT_SET}", "x": "a-${HOME_X}-b"}}})
    gateway = Gateway(config, environ={"HOME_X": "1"})
    assert gateway.observe_tags == {"sid": "", "x": "a-1-b"}


# ---------------------------------------------------------------- records declared in the configuration


def test_records_declared_field_by_field_replace_the_preset_with_no_code(upstream, tmp_path):
    records_toml = [
        {"source": "call", "fields": {"event": "=model_call", "who": "tag.team", "model": "call.model", "usd": "call.cost_usd",
                                       "tokens": {"in": "call.input_tokens", "out": "call.output_tokens"}, "n": "=3"}},
        {"source": "tool", "fields": {"event": "=tool", "name": "tool.name", "position": "tool.index"}},
    ]
    records, _ = run(upstream, tmp_path, ("responses",), observe=True,
                     **out(tmp_path, preset="aisdlc", tags={"team": "blue"}, records=records_toml))
    assert records == [
        {"event": "model_call", "who": "blue", "model": "openai/luna", "usd": 0.0009, "tokens": {"in": 3000, "out": 40}, "n": 3},
        {"event": "tool", "name": "shell", "position": 0}, {"event": "tool", "name": "apply_patch", "position": 1}]


def test_the_aisdk_preset_is_the_whole_call_and_the_tags(upstream, tmp_path):
    (record,) = run(upstream, tmp_path, ("openai",), observe=1, **out(tmp_path, tags={"team": "blue"}))[0]
    assert record["type"] == "model_call" and record["tags"] == {"team": "blue"}
    assert GatewayCall.model_validate(record["call"]).model == "deepseek/x"


def test_a_field_from_nowhere_or_from_the_wrong_source_is_refused_when_the_configuration_is_read():
    with pytest.raises(ValidationError, match="not call"):
        ObserveRecord(source="call", fields={"x": "prompt.text"})
    with pytest.raises(ValidationError, match="only there in a usage record"):
        ObserveRecord(source="call", fields={"x": "usage.tokens"})
    with pytest.raises(ValidationError, match="only there in a tool record"):
        ObserveRecord(source="usage", fields={"x": {"y": "tool.name"}})
    with pytest.raises(ValidationError):
        ObserveOutput(preset="other")


def test_records_are_made_without_a_server():
    call = GatewayCall(ts=1.5, wire="openai", path="/v1/chat/completions", status=429, model="m", tool_calls=("a",))
    rows = observe.records(call, ObserveOutput(preset="aisdlc"), {})
    assert [r["table"] for r in rows] == ["pl_spans", "act_tool_calls"], "no usage row when no token was counted"
    assert rows[0]["status"] == "error" and rows[0]["at"] == 1500 and rows[0]["sid"] is None


# ---------------------------------------------------------------- tags from each call's headers


def test_tags_from_headers_name_each_call_s_run_and_the_header_does_not_go_upstream(upstream, tmp_path):
    headers = {"openai": {"X-AISDLC-SID": "child-a", "X-AISDLC-Plan": "9"}, "responses": {"x-aisdlc-sid": "child-b"}}
    records, _ = run(upstream, tmp_path, ("anthropic", "openai", "responses"), observe=1, headers=headers,
                     environ={"AISDLC_SID": "from-env"},
                     **out(tmp_path, preset="aisdlc", tags={"sid": "${AISDLC_SID}", "plan": "1"},
                           tags_from_headers={"sid": "X-AISDLC-SID", "plan": "X-AISDLC-Plan"}))
    spans = [r for r in records if r["table"] == "pl_spans"]
    assert [(s["sid"], s["attrs"]["plan"]) for s in spans] == [("from-env", "1"), ("child-a", "9"), ("child-b", "1")]
    usage_sids = {(r["message_id"], r["sid"]) for r in records if r["table"] == "pl_usage"}
    assert usage_sids == {("msg_A1", "from-env"), ("gen-C1", "child-a"), ("resp_R1", "child-b")}, "every row of a call: its run"
    assert all("x-aisdlc-sid" not in h and "x-aisdlc-plan" not in h for h in upstream.headers), "kept from the upstream"


def test_a_long_header_value_is_cut_and_without_the_setting_headers_go_on_as_before(upstream, tmp_path):
    long = {"responses": {"X-AISDLC-SID": "s" * 500}}
    records, _ = run(upstream, tmp_path, ("responses",), observe=1, headers=long,
                     **out(tmp_path, preset="aisdlc", tags_from_headers={"sid": "X-AISDLC-SID"}))
    assert {len(r["sid"]) for r in records} == {200}
    upstream.headers.clear()
    (tmp_path / "observe.jsonl").unlink()
    records, _ = run(upstream, tmp_path, ("responses",), observe=1, headers={"responses": {"X-AISDLC-SID": "x"}},
                     **out(tmp_path, preset="aisdlc"))
    assert upstream.headers[0]["x-aisdlc-sid"] == "x", "no tags_from_headers: the header goes on untouched"
    assert {r["sid"] for r in records} == {None}
