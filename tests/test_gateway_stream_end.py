"""How a streamed answer ended: the gateway notes on each streamed call whether its closing event came, the type of the last
event it saw (never its content), and who hung up first, so calls whose usage, and so cost, never arrived can be found."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from aisdk.config_loader import gateway_config_from_dict
from aisdk.contract.gateway import GatewayCall
from aisdk.core import gateway as gw
from aisdk.gateway import Gateway

ENV = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
FULL = [
    'data: {"type":"response.created","response":{"id":"r1","model":"openai/x"}}\n', "\n",
    'data: {"type":"response.output_text.delta","delta":"hi"}\n', "\n",
    'data: {"type":"response.completed","response":{"id":"r1","model":"openai/x","usage":{"input_tokens":50,"output_tokens":3,'
    '"cost":0.0001}}}\n', "\n",
]
CUT = FULL[:4]  # the text came, the closing event with the usage did not


def reader_after(*lines: str) -> gw.AnswerReader:
    reader = gw.AnswerReader("responses")
    for line in lines:
        reader.line(line.encode())
    return reader


# ---------------------------------------------------------------- the reader


def test_each_wire_s_closing_event_finishes_the_stream():
    assert reader_after(*FULL).finished and reader_after(*FULL).last_event == "response.completed"
    assert reader_after('data: {"type":"message_stop"}\n').finished
    assert reader_after('data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n').finished
    assert reader_after("data: [DONE]\n").last_event == "[DONE]"
    assert reader_after('data: {"type":"response.failed"}\n').finished and reader_after('data: {"type":"error"}\n').finished


def test_a_stream_cut_short_is_not_finished_and_keeps_only_the_name_of_its_last_event():
    reader = reader_after(*CUT, "data: not json\n", ": keep-alive\n")
    assert not reader.finished and reader.last_event == "response.output_text.delta"
    assert reader_after('data: {"choices":[{"delta":{"content":"secret"}}],"object":"chat.completion.chunk"}\n').last_event == \
        "chat.completion.chunk"


# ---------------------------------------------------------------- the server


class Upstream:
    """A fake upstream that sends ``lines`` as a stream, ``pause`` seconds apart, then hangs up."""

    def __init__(self, lines: list[str], pause: float = 0.0, stream: bool = True):
        self.lines, self.pause, self.stream, self.stopped = lines, pause, stream, threading.Event()
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def do_POST(self):  # noqa: N802
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(200)
                if not upstream.stream:
                    payload = b'{"id":"r1","model":"openai/x","usage":{"input_tokens":5,"output_tokens":1}}'
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                try:
                    for line in upstream.lines:
                        self.wfile.write(line.encode())
                        self.wfile.flush()
                        time.sleep(upstream.pause)
                except OSError:
                    upstream.stopped.set()  # the gateway closed its side: the upstream stops generating

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/api"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def gateway_for(upstream: Upstream, ledger: Path) -> Gateway:
    config = gateway_config_from_dict({"listen": "127.0.0.1:0", "upstream": upstream.url, "ledger": str(ledger)})
    return Gateway(config, environ={})


def raw_post(gateway: Gateway, body: dict, read_all: bool = True) -> bytes:
    """POST over a plain socket; with ``read_all`` false, read the headers and one chunk, then hang up."""
    payload = json.dumps(body).encode()
    with socket.create_connection(("127.0.0.1", gateway.port), timeout=10) as conn:
        conn.sendall(b"POST /v1/responses HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                     + f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
        if not read_all:
            return conn.recv(256)
        data = b""
        while chunk := conn.recv(65536):
            data += chunk
        return data


def lines_of(ledger: Path, count: int = 1, wait: float = 5.0) -> list[dict]:
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if ledger.exists() and len(lines := ledger.read_text().splitlines()) >= count:
            return [json.loads(line) for line in lines]
        time.sleep(0.02)
    raise AssertionError(f"the ledger did not get {count} line(s)")


STREAM = {"model": "openai/x", "stream": True, "input": "hi"}


@pytest.mark.parametrize("lines, end, last, cost", [
    (FULL, "complete", "response.completed", 0.0001),
    (CUT, "upstream_closed", "response.output_text.delta", None),
])
def test_the_ledger_says_how_the_upstream_s_stream_ended(tmp_path, lines, end, last, cost):
    upstream = Upstream(lines)
    try:
        with gateway_for(upstream, tmp_path / "ledger.jsonl") as gateway:
            data = raw_post(gateway, STREAM)
    finally:
        upstream.close()
    assert data.endswith("".join(lines).encode()), "the stream reaches the harness whole, its last line too"
    (line,) = lines_of(tmp_path / "ledger.jsonl")
    assert (line["stream_end"], line["last_event"], line["cost_usd"]) == (end, last, cost)
    assert GatewayCall.model_validate(line).unfinished == (end != "complete")


def test_a_harness_that_hangs_up_mid_stream_is_noted_and_the_upstream_is_closed_too(tmp_path):
    upstream = Upstream(CUT + ['data: {"type":"response.output_text.delta","delta":"x"}\n\n'] * 400, pause=0.005)
    try:
        with gateway_for(upstream, tmp_path / "ledger.jsonl") as gateway:
            assert raw_post(gateway, STREAM, read_all=False).startswith(b"HTTP/1.")
            (line,) = lines_of(tmp_path / "ledger.jsonl")
            assert upstream.stopped.wait(5), "the gateway stopped reading, so the upstream stopped sending"
    finally:
        upstream.close()
    assert (line["stream_end"], line["cost_usd"]) == ("harness_closed", None)
    assert line["last_event"] == "response.output_text.delta"


def test_an_answer_that_is_not_streamed_has_no_stream_end(tmp_path):
    upstream = Upstream([], stream=False)
    try:
        with gateway_for(upstream, tmp_path / "ledger.jsonl") as gateway:
            raw_post(gateway, {"model": "openai/x", "input": "hi"})
    finally:
        upstream.close()
    (line,) = lines_of(tmp_path / "ledger.jsonl")
    assert (line["stream_end"], line["last_event"]) == (None, None)
    assert not GatewayCall.model_validate(line).unfinished


# ---------------------------------------------------------------- the ledger and the reports


def call(stream_end=None, session="s1", **kw) -> GatewayCall:
    return GatewayCall(ts=kw.pop("ts", 1.0), wire="responses", path="/v1/responses", model="openai/x", host="OpenAI",
                       status=kw.pop("status", 200), stream=stream_end is not None, stream_end=stream_end, session=session, **kw)


def test_an_old_ledger_line_without_the_new_fields_still_reads():
    old = {"ts": 1.0, "wire": "openai", "path": "/v1/chat/completions", "status": 200, "stream": True}
    (read,) = gw.read_ledger([json.dumps(old)])
    assert (read.stream_end, read.last_event, read.unfinished) == (None, None, False)


def test_every_summary_counts_the_unfinished_streams():
    calls = [call("complete", cost_usd=0.001), call("upstream_closed"), call("harness_closed", session="s2", ts=2.0), call()]
    assert [r.unfinished for r in gw.summarize(calls)] == [2]
    assert [(r.session, r.unfinished) for r in gw.summarize_sessions(calls)] == [("s1", 1), ("s2", 1)]
    assert sum(r.unfinished for r in gw.summarize_agents(calls)) == 2


def report(ledger: Path, *extra: str) -> list[str]:
    done = subprocess.run([sys.executable, "-m", "aisdk", "gateway", "report", "--ledger", str(ledger), *extra],
                          capture_output=True, text=True, timeout=60, env=ENV)
    assert done.returncode == 0, done.stderr
    return done.stdout.splitlines()


def test_the_reports_show_the_unfinished_column_and_say_so_on_the_total_line(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("".join(c.model_dump_json() + "\n" for c in [call("complete", cost_usd=0.001), call("upstream_closed")]))
    by_host = report(ledger)
    assert by_host[0].split()[-2:] == ["unfinished", "empty"] and by_host[1].split()[-2:] == ["1", "0"]
    assert by_host[-1].endswith(", 1 streams cut short (their cost may be missing)")
    by_session = report(ledger, "--by", "session")
    assert by_session[0].split()[-2:] == ["unfinished", "empty"] and by_session[1].split()[-2:] == ["1", "0"]
    assert "1 streams cut short" in by_session[-1]
    assert json.loads("\n".join(report(ledger, "--json")))[0]["unfinished"] == 1
    ledger.write_text(call("complete", cost_usd=0.001).model_dump_json() + "\n")
    assert "cut short" not in report(ledger)[-1], "nothing is said when every stream ended"


# ---------------------------------------------------------------- empty answers and the last named event

EMPTY_RESPONSES = ['data: {"type":"response.created","response":{"id":"r1","service_tier":"auto"}}\n', "\n",
                   'data: {"type":"response.failed","response":{"id":"r1","usage":null}}\n', "\n", "data: [DONE]\n", "\n"]


def test_the_last_event_is_the_named_one_before_done():
    assert reader_after(*FULL, "data: [DONE]\n").last_event == "response.completed"
    chat = reader_after('data: {"object":"chat.completion.chunk","choices":[{"delta":{},"finish_reason":"stop"}]}\n', "data: [DONE]\n")
    assert chat.finished and chat.last_event == "chat.completion.chunk"
    assert reader_after("data: [DONE]\n").last_event == "[DONE]", "only when nothing came before it"


def test_an_answer_with_no_token_and_no_cost_is_an_empty_answer_and_a_cut_one_is_not():
    assert call("complete").empty_answer and call().empty_answer, "streamed or not"
    assert not call("upstream_closed").empty_answer and not call("harness_closed").empty_answer
    assert not call("complete", input_tokens=5).empty_answer and not call("complete", cost_usd=0.0).empty_answer
    assert not call(status=429).empty_answer and not call(refused="budget", status=402).empty_answer
    (old,) = gw.read_ledger([json.dumps({"ts": 1.0, "wire": "openai", "path": "/v1/chat/completions", "status": 200,
                                         "input_tokens": 9, "output_tokens": 1, "cost_usd": 0.1})])
    assert not old.empty_answer


def test_the_server_logs_an_empty_answer_and_the_reports_count_it(tmp_path):
    upstream = Upstream(EMPTY_RESPONSES)
    ledger = tmp_path / "ledger.jsonl"
    try:
        config = gateway_config_from_dict({"listen": "127.0.0.1:0", "upstream": upstream.url, "ledger": str(ledger)})
        log: list[str] = []
        with Gateway(config, environ={}, log=log.append) as gateway:
            raw_post(gateway, STREAM)
    finally:
        upstream.close()
    (line,) = lines_of(ledger)
    assert (line["stream_end"], line["last_event"], line["host"], line["cost_usd"]) == \
        ("complete", "response.failed", "tier:auto", None)
    assert any("empty answer (no token, no cost)" in entry for entry in log)
    calls = gw.read_ledger(ledger.read_text().splitlines()) + [call("complete", input_tokens=10, cost_usd=0.001, ts=2.0)]
    assert [(r.empty, r.unpriced) for r in gw.summarize(calls) if r.empty] == [(1, 1)], "an empty answer is among the unpriced"
    assert sum(r.empty for r in gw.summarize_sessions(calls)) == sum(r.empty for r in gw.summarize_agents(calls)) == 1
    ledger.write_text("".join(c.model_dump_json() + "\n" for c in calls))
    by_host = report(ledger)
    assert by_host[-1].endswith(", 1 empty answers (no token, nothing charged)") and "cut short" not in by_host[-1]
    assert sum(row["empty"] for row in json.loads("\n".join(report(ledger, "--json")))) == 1
    assert "1 empty answers" in report(ledger, "--by", "session")[-1]
