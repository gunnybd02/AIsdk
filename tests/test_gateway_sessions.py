"""The gateway's ledger by session: each call keeps a hash of the conversation it belongs to (never the id itself), so a report
can show one row per run with the prefill it sent in all, not only its cache hit rate."""
import json
import os
import subprocess
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from aisdk.config_loader import gateway_config_from_dict
from aisdk.contract import GatewayCall
from aisdk.core import gateway as gw
from aisdk.gateway import Gateway

SRC = Path(__file__).resolve().parents[1] / "src"
ENV = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1"}
RAW_SESSION = "0f4c2a9e-session-of-a-claude-code-run"


def call(session, ts, **kw):
    return GatewayCall(**{"ts": ts, "wire": "anthropic", "path": "/v1/messages", "status": 200, "model": "deepseek/x",
                          "session": session, **kw})


def report(ledger: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "aisdk", "gateway", "report", "--ledger", str(ledger), *extra],
                          capture_output=True, text=True, timeout=30, env=ENV)


def test_the_session_key_is_a_short_hash_never_the_id():
    key = gw.session_key(RAW_SESSION)
    assert len(key) == 12 and all(c in "0123456789abcdef" for c in key) and RAW_SESSION not in key
    assert key == gw.session_key(RAW_SESSION) != gw.session_key(RAW_SESSION + "x")
    assert gw.session_key(None) is None and gw.session_key("") is None


def test_an_old_ledger_line_without_a_session_still_reads():
    old = {"ts": 1.0, "wire": "anthropic", "path": "/v1/messages", "status": 200, "input_tokens": 10}
    assert gw.read_ledger([json.dumps(old)])[0].session is None


def test_fresh_tokens_are_the_prompt_neither_read_from_nor_written_to_the_cache():
    rows = gw.summarize([call("a", 1, input_tokens=10000, cache_read_tokens=8000, cache_write_tokens=1500, output_tokens=10)])
    assert rows[0].fresh_tokens == 500 and rows[0].cache_write_tokens == 1500
    agents = gw.summarize_agents([call("a", 1, input_tokens=100, cache_read_tokens=100)])
    assert agents[0].fresh_tokens == 0


def test_sessions_are_rows_in_the_order_they_started_with_their_whole_prefill():
    calls = [call("bbb", 20, input_tokens=40000, cache_read_tokens=39000, output_tokens=100, cost_usd=0.002),
             call("aaa", 10, input_tokens=10000, cache_read_tokens=0, cache_write_tokens=10000, output_tokens=50, cost_usd=0.004),
             call("aaa", 11, input_tokens=12000, cache_read_tokens=10000, output_tokens=60, cost_usd=0.001, model="other/y"),
             call("bbb", 21, input_tokens=42000, cache_read_tokens=41500, output_tokens=80, cost_usd=0.002),
             call(None, 5, input_tokens=300, output_tokens=5)]
    rows = gw.summarize_sessions(calls)
    assert [(r.session, r.calls, r.started) for r in rows] == [("-", 1, 5), ("aaa", 2, 10), ("bbb", 2, 20)]
    _, a, b = rows
    assert a.input_tokens == 22000 and a.prefill_per_call == 11000 and a.fresh_tokens == 2000 and a.models == {"deepseek/x", "other/y"}
    assert b.input_tokens == 82000 and b.hit_rate == pytest.approx(80500 / 82000) and b.fresh_tokens == 1500
    assert a.cost_usd == pytest.approx(0.005) and b.cost_usd == pytest.approx(0.004)
    assert b.hit_rate > a.hit_rate and b.input_tokens > a.input_tokens, "the higher hit rate is the run that sent more"


@pytest.fixture
def upstream():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            payload = json.dumps({"provider": "DeepInfra", "model": "deepseek/x",
                                  "usage": {"input_tokens": 5, "output_tokens": 1, "cost": 0.0001}}).encode()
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


def test_the_server_writes_the_hashed_session_and_the_report_has_a_row_per_run(tmp_path, upstream):
    ledger = tmp_path / "ledger.jsonl"
    config = gateway_config_from_dict({"listen": "127.0.0.1:0", "upstream": upstream, "ledger": str(ledger)})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with Gateway(config, environ={}) as gateway:
        for headers in ({"x-claude-code-session-id": RAW_SESSION}, {"x-claude-code-session-id": RAW_SESSION}, {"x-session-id": "other"},
                        {}):
            request = urllib.request.Request(gateway.base_url + "/v1/messages", method="POST",
                                             headers={"Content-Type": "application/json", **headers},
                                             data=json.dumps({"model": "deepseek/x", "messages": []}).encode())
            opener.open(request, timeout=10).read()
    text = ledger.read_text()
    lines = [json.loads(line) for line in text.splitlines()]
    assert [line["session"] for line in lines] == [gw.session_key(RAW_SESSION)] * 2 + [gw.session_key("other"), None]
    assert RAW_SESSION not in text and "other\"" not in text

    done = report(ledger, "--by", "session")
    assert done.returncode == 0, done.stderr
    out = done.stdout.splitlines()
    assert out[0].split()[:2] == ["session", "started"] and len(out) == 5
    first = next(line for line in out if line.startswith(gw.session_key(RAW_SESSION)))
    assert first.split()[3:5] == ["2", "10"], "two calls, a prefill of 5 tokens each"
    assert out[-1] == "total: 3 sessions, 4 calls, prefill 20 tokens (fresh 20), $0.000400; '-' holds the calls that named no session"
    rows = json.loads(report(ledger, "--by", "session", "--json").stdout)
    assert [(r["calls"], r["prefill_per_call"], r["fresh_tokens"]) for r in rows if r["session"] == gw.session_key(RAW_SESSION)] == [(2, 5.0, 10)]

    by_host = report(ledger).stdout.splitlines()
    assert by_host[0].split()[3:7] == ["prefill", "cached", "hit", "fresh"]
    assert json.loads(report(ledger, "--json").stdout)[0]["fresh_tokens"] == 20
