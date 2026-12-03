"""The gateway's ledger by agent: each call carries the hash and first line of its system prompt, so the main agent of a harness
and each of its subagents can be summed up apart, with ``aisdk gateway report --by agent``."""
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
MAIN = "You are an interactive coding assistant.\nHelp the user with software tasks."
REVIEWER = "You review code. List at most three problems."


def test_the_agent_is_the_hash_and_first_line_of_the_system_prompt_in_both_wires():
    anthropic = {"system": [{"type": "text", "text": "\n" + MAIN}, {"type": "text", "text": "more"}], "messages": []}
    h, label = gw.agent_of(anthropic, "anthropic")
    assert label == "You are an interactive coding assistant." and len(h) == 12
    assert gw.agent_of({"system": REVIEWER, "messages": []}, "anthropic")[1] == REVIEWER
    openai = {"messages": [{"role": "system", "content": REVIEWER}, {"role": "user", "content": "hi"}]}
    assert gw.agent_of(openai, "openai") == gw.agent_of({"system": REVIEWER}, "anthropic")
    assert gw.agent_of({"messages": [{"role": "user", "content": "hi"}]}, "openai") == (None, None)
    long = gw.agent_of({"system": "x" * 100}, "anthropic")[1]
    assert len(long) == gw.AGENT_LABEL_CHARS and long.endswith("…")
    assert gw.agent_of({"system": MAIN + " "}, "anthropic")[0] != gw.agent_of({"system": MAIN + "!"}, "anthropic")[0]
    billed = {"system": [{"type": "text", "text": "x-anthropic-billing-header: cc_version=2.1; cc_entrypoint=sdk-cli"},
                         {"type": "text", "text": REVIEWER}]}
    assert gw.agent_of(billed, "anthropic")[1] == REVIEWER, "a header line first does not name the agent"
    assert gw.agent_of({"system": "x-only-header: 1"}, "anthropic")[1] == "x-only-header: 1"


def test_agents_that_share_the_start_of_their_prompt_are_named_by_their_own_first_line():
    preamble = "x-anthropic-billing-header: cc_version=2.1\nYou are an agent built on an SDK.\nUse the tools well.\n"
    namer = gw.AgentNamer()
    main = {"system": preamble + "Help the user with software tasks.\ncwd: /work"}
    sub = {"system": preamble + REVIEWER + "\nBe brief.\ncwd: /work"}
    assert namer.name(main, "anthropic")[1] == "You are an agent built on an SDK."
    assert namer.name(sub, "anthropic")[1] == REVIEWER, "the subagent is named by the first line only it has"
    assert namer.name(main, "anthropic") == gw.agent_of(main, "anthropic")[:1] + ("You are an agent built on an SDK.",)
    assert namer.name({"system": "   "}, "anthropic") == (None, None)


def call(system_hash, agent, **kw):
    return GatewayCall(**{"ts": 0, "wire": "anthropic", "path": "/v1/messages", "status": 200, "model": "deepseek/x",
                          "system_hash": system_hash, "agent": agent, **kw})


def test_the_ledger_is_summed_up_by_agent_most_expensive_first():
    calls = [call("aaa", "main", input_tokens=10000, cache_read_tokens=9000, output_tokens=50, cost_usd=0.001),
             call("aaa", "main", input_tokens=12000, cache_read_tokens=11000, output_tokens=40, cost_usd=0.001),
             call("bbb", "reviewer", input_tokens=8000, cache_read_tokens=0, cache_write_tokens=8000, output_tokens=90,
                  cost_usd=0.004, model="anthropic/claude-haiku"),
             call(None, None, cost_usd=None)]
    rows = gw.summarize_agents(calls)
    assert [(r.agent, r.calls) for r in rows] == [("reviewer", 1), ("main", 2), ("(no system prompt)", 1)]
    reviewer, main, _ = rows
    assert reviewer.hit_rate == 0 and reviewer.cache_write_tokens == 8000 and reviewer.models == {"anthropic/claude-haiku"}
    assert main.cost_usd == pytest.approx(0.002) and main.hit_rate == pytest.approx(20000 / 22000)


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


def test_the_server_writes_the_agent_of_each_call_and_the_report_sums_it_up(tmp_path, upstream):
    config = gateway_config_from_dict({"listen": "127.0.0.1:0", "upstream": upstream, "ledger": str(tmp_path / "ledger.jsonl")})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with Gateway(config, environ={}) as gateway:
        for system in (MAIN, MAIN, REVIEWER):
            request = urllib.request.Request(gateway.base_url + "/v1/messages", method="POST", headers={"Content-Type": "application/json"},
                                             data=json.dumps({"model": "deepseek/x", "system": system, "messages": []}).encode())
            opener.open(request, timeout=10).read()
    lines = [json.loads(line) for line in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert [line["agent"] for line in lines] == ["You are an interactive coding assistant."] * 2 + [REVIEWER]
    assert lines[0]["system_hash"] == lines[1]["system_hash"] != lines[2]["system_hash"]
    done = subprocess.run([sys.executable, "-m", "aisdk", "gateway", "report", "--ledger", str(tmp_path / "ledger.jsonl"), "--by", "agent"],
                          capture_output=True, text=True, timeout=30, env={**os.environ, "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1"})
    assert done.returncode == 0, done.stderr
    out = done.stdout.splitlines()
    assert out[0].startswith("agent (first line of its system prompt)") and out[1].startswith("You are an interactive coding assistant.")
    assert out[1].split()[-7] == "2" and out[2].startswith(REVIEWER[:40]) and out[-1] == "total: 2 agents, 3 calls, $0.000300"
    as_json = subprocess.run([sys.executable, "-m", "aisdk", "gateway", "report", "--ledger", str(tmp_path / "ledger.jsonl"), "--by", "agent",
                              "--json"], capture_output=True, text=True, timeout=30,
                             env={**os.environ, "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1"})
    assert [r["calls"] for r in json.loads(as_json.stdout)] == [2, 1]
