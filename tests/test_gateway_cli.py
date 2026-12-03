"""``aisdk gateway serve`` and ``aisdk gateway report`` from the command line, in a child process against a fake upstream."""
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from aisdk.contract import GatewayCall

SRC = Path(__file__).resolve().parents[1] / "src"
ENV = {**{k: v for k, v in os.environ.items() if k not in ("OPENROUTER_API_KEY", "OPENROUTERKEY1")},
       "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1"}


@pytest.fixture
def upstream():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            payload = json.dumps({"provider": "DeepInfra", "model": "deepseek/x", "usage": {
                "input_tokens": 10, "cache_read_input_tokens": 90, "output_tokens": 3, "cost": 0.00005}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/api"
    server.shutdown()
    server.server_close()


def config_file(tmp_path, upstream, **extra):
    lines = ['listen = "127.0.0.1:0"', f'upstream = "{upstream}"', f'ledger = "{tmp_path / "ledger.jsonl"}"',
             *(f"{k} = {json.dumps(v)}" for k, v in extra.items()),
             "[[routes]]", 'match = "deepseek/"', 'hosts = ["deepinfra/fp8", "sail-research/fp4/us"]']
    path = tmp_path / "gateway.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def cli(*args, env=None, timeout=30):
    return subprocess.run([sys.executable, "-m", "aisdk", "gateway", *args], capture_output=True, text=True, env=env or ENV,
                          timeout=timeout)


def start(path, env=None):
    child = subprocess.Popen([sys.executable, "-m", "aisdk", "gateway", "serve", "--config", str(path)], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, env=env or ENV)
    lines = []
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        line = child.stdout.readline()
        if not line:
            break
        lines.append(line.rstrip("\n"))
        if line.startswith("Stop with Ctrl-C"):
            return child, lines
    child.kill()
    raise AssertionError(f"the gateway did not start: {lines} {child.stderr.read()}")


def test_serve_prints_where_it_listens_and_how_to_point_harnesses_at_it_then_stops_cleanly(tmp_path, upstream):
    child, lines = start(config_file(tmp_path, upstream, max_usd=3.0))
    try:
        base = lines[0].split(" on ")[1].split(" -> ")[0]
        assert base.startswith("http://127.0.0.1:") and lines[0].endswith(f"-> {upstream}")
        text = "\n".join(lines)
        for needle in ("key: passed on from each caller", "budget: $3.00 (spent $0.0000 so far)",
                       "route: deepseek/ -> deepinfra/fp8, sail-research/fp4/us", f"ANTHROPIC_BASE_URL={base}", f"base URL {base}/v1"):
            assert needle in text, needle
        request = urllib.request.Request(base + "/v1/messages", method="POST", headers={"Content-Type": "application/json"},
                                         data=json.dumps({"model": "deepseek/x", "messages": []}).encode())
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as answer:
            assert json.loads(answer.read())["provider"] == "DeepInfra"
    finally:
        child.send_signal(signal.SIGINT)
        code = child.wait(timeout=10)
    assert code == 0
    assert "[gateway] 200 deepseek/x via DeepInfra" in child.stderr.read()
    assert len((tmp_path / "ledger.jsonl").read_text().splitlines()) == 1


def test_serve_names_the_key_variable_and_never_prints_the_key(tmp_path, upstream):
    secret = "sk-or-v1-" + "s" * 40
    child, lines = start(config_file(tmp_path, upstream), env={**ENV, "OPENROUTERKEY1": secret})
    child.send_signal(signal.SIGINT)
    child.wait(timeout=10)
    text = "\n".join(lines) + child.stderr.read()
    assert "key: from OPENROUTERKEY1" in text and secret not in text


def test_a_wrong_configuration_exits_with_2_and_says_what_is_wrong(tmp_path, upstream):
    done = cli("serve", "--config", str(tmp_path / "missing.toml"))
    assert done.returncode == 2 and "cannot read the configuration" in done.stderr
    bad = tmp_path / "bad.toml"
    bad.write_text('api_key = "sk-or-v1-abcdefabcdef"\n', encoding="utf-8")
    done = cli("serve", "--config", str(bad))
    assert done.returncode == 2 and "key_env" in done.stderr and "abcdef" not in done.stderr
    done = cli("serve", "--config", str(config_file(tmp_path, upstream)), "--listen", "0.0.0.0:8787")
    assert done.returncode == 2 and "allow_remote" in done.stderr


def test_a_port_in_use_exits_with_1(tmp_path, upstream):
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen()
    try:
        done = cli("serve", "--config", str(config_file(tmp_path, upstream)), "--listen", f"127.0.0.1:{taken.getsockname()[1]}")
    finally:
        taken.close()
    assert done.returncode == 1 and "cannot listen" in done.stderr


def write_ledger(path):
    calls = [GatewayCall(ts=1, wire="anthropic", path="/v1/messages", model="deepseek/x", host="DeepInfra", status=200,
                         input_tokens=1000, cache_read_tokens=900, output_tokens=10, cost_usd=0.0003),
             GatewayCall(ts=2, wire="anthropic", path="/v1/messages", model="deepseek/x", host="Sail Research", previous_host="DeepInfra",
                         status=200, input_tokens=1000, cache_read_tokens=0, output_tokens=10, cost_usd=0.0001),
             GatewayCall(ts=3, wire="openai", path="/v1/chat/completions", model="deepseek/x", status=402, refused="budget")]
    path.write_text("".join(c.model_dump_json() + "\n" for c in calls), encoding="utf-8")


def test_report_sums_the_ledger_by_model_and_host(tmp_path, upstream):
    write_ledger(tmp_path / "ledger.jsonl")
    done = cli("report", "--config", str(config_file(tmp_path, upstream)))
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert lines[0].split()[:3] == ["model", "host", "calls"] and len(lines) == 5
    assert lines[1].split()[:3] == ["deepseek/x", "DeepInfra", "1"] and "90%" in lines[1]
    assert lines[2].split()[:3] == ["deepseek/x", "Sail", "Research"]
    assert lines[-1] == "total: 3 calls, $0.000400, cache hit 45%, 1 host changes, 1 refused, 0 without a cost"


def test_report_as_json_and_from_a_ledger_path(tmp_path):
    write_ledger(tmp_path / "other.jsonl")
    done = cli("report", "--ledger", str(tmp_path / "other.jsonl"), "--json")
    rows = json.loads(done.stdout)
    assert done.returncode == 0 and [(r["host"], r["calls"]) for r in rows] == [("DeepInfra", 1), ("Sail Research", 1), ("refused", 1)]
    assert rows[0]["hit_rate"] == 0.9


def test_report_without_a_ledger_says_so(tmp_path):
    done = cli("report", "--ledger", str(tmp_path / "none.jsonl"))
    assert done.returncode == 1 and "no ledger" in done.stderr
