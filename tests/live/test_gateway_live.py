"""The gateway on the real network: Claude Code with DeepSeek through it stays on the listed hosts and its ledger has the real cost;
Claude without cache marks of its own is cached thanks to the marks the gateway adds; Claude Code stops when the budget is spent.
Runs only with AISDK_LIVE=1 (and Claude Code installed for two of the cases)."""
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

from aisdk.config_loader import gateway_config_from_dict
from aisdk.contract import GatewayCall
from aisdk.gateway import Gateway

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
import cc_replay as cr  # noqa: E402

pytestmark = pytest.mark.live
needs_claude_code = pytest.mark.skipif(shutil.which("claude") is None, reason="needs the Claude Code CLI")
HOSTS = ["deepinfra/fp8", "sail-research/fp4/us"]
HOST_NAMES = {"DeepInfra", "Sail Research"}
CLAUDE = "anthropic/claude-haiku-5.5"
LONG_SYSTEM = ("You are a meticulous assistant for a logistics company. Reference notes follow; answer in one word.\n" +
               "\n".join(f"Note {i}: warehouse {i % 7} ships {100 + i} pallets on day {i % 28 + 1}, route R{i:03d}, carrier C{i % 5}."
                         for i in range(1, 140)))


def make_gateway(tmp_path, **extra):
    config = gateway_config_from_dict({"listen": "127.0.0.1:0", "ledger": str(tmp_path / "ledger.jsonl"),
                                       "routes": [{"match": "deepseek/", "hosts": HOSTS}], **extra})
    return Gateway(config, environ={})  # the caller's placeholder goes on; the network proxy adds the real key


def ledger(tmp_path) -> list[GatewayCall]:
    path = tmp_path / "ledger.jsonl"
    return [GatewayCall.model_validate_json(line) for line in path.read_text().splitlines()] if path.exists() else []


def claude_code(gateway, task, max_turns=6):
    work, cfg = Path(tempfile.mkdtemp(prefix="gw-work-")), Path(tempfile.mkdtemp(prefix="gw-cfg-"))
    (work / "a.py").write_text("def add(a, b):\n    return a - b\n")
    started = time.monotonic()
    done = subprocess.run(cr.claude_command(task, max_turns), cwd=work, env=cr.claude_env(work, cfg, base_url=gateway.base_url),
                          capture_output=True, text=True, timeout=300)
    return done, cr.parse_stream(done.stdout.splitlines()), work, time.monotonic() - started


@needs_claude_code
def test_claude_code_with_deepseek_through_the_gateway_stays_on_the_listed_hosts(tmp_path, report):
    with make_gateway(tmp_path) as gateway:
        done, stream, work, seconds = claude_code(gateway, "Read a.py, fix add so it returns the sum, then stop.")
    calls = ledger(tmp_path)
    report(exit=done.returncode, calls=len(calls), hosts=sorted({c.host for c in calls}), seconds=round(seconds, 1),
           cost=round(sum(c.cost_usd or 0 for c in calls), 6), cache=[c.cache_read_tokens for c in calls],
           marks=sum(c.marks_added for c in calls))
    assert done.returncode == 0 and "return a + b" in (work / "a.py").read_text()
    assert calls and all(c.status == 200 and c.host in HOST_NAMES and c.route == "deepseek/" for c in calls)
    assert not any(c.host_changed for c in calls) and sum(c.marks_added for c in calls) == 0
    assert abs(sum(c.cost_usd or 0 for c in calls) - stream.calls_cost) < 1e-6, "the ledger has the cost the stream reported"
    assert [t.host for t in stream.turns] == [c.host for c in calls]


def ask(base, body):
    request = urllib.request.Request(base + "/v1/messages", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "anthropic-version": "2023-06-01",
                                              "Authorization": "Bearer proxy-injected"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=120) as answer:
        return json.loads(answer.read())


def test_claude_without_marks_of_its_own_is_cached_thanks_to_the_gateway(tmp_path, report):
    rows = {}
    for marks in ("auto", "none"):
        folder = tmp_path / marks
        with make_gateway(folder, cache={"marks": marks}) as gateway:
            for question in ("Which carrier handles route R041?", "Which carrier handles route R042?"):
                ask(gateway.base_url, {"model": CLAUDE, "max_tokens": 20, "system": LONG_SYSTEM,
                                       "messages": [{"role": "user", "content": question}]})
        rows[marks] = ledger(folder)
    auto, none = rows["auto"], rows["none"]
    report(auto=[(c.cache_read_tokens, c.cache_write_tokens, c.cost_usd, c.marks_added) for c in auto],
           none=[(c.cache_read_tokens, c.cache_write_tokens, c.cost_usd, c.marks_added) for c in none])
    assert all(c.marks_added >= 1 for c in auto) and all(c.marks_added == 0 for c in none)
    assert auto[1].cache_read_tokens > 1000, "the second call reads the system prompt from the cache"
    assert none[0].cache_read_tokens == none[1].cache_read_tokens == 0, "without marks Claude caches nothing"
    assert auto[1].cost_usd < none[1].cost_usd


@needs_claude_code
def test_claude_code_stops_with_a_message_when_the_budget_is_spent(tmp_path, report):
    spent = GatewayCall(ts=time.time(), wire="anthropic", path="/v1/messages", model="deepseek/x", status=200, cost_usd=0.02)
    (tmp_path / "ledger.jsonl").write_text(spent.model_dump_json() + "\n")
    with make_gateway(tmp_path, max_usd=0.01) as gateway:
        done, stream, _, seconds = claude_code(gateway, "Say hi.", max_turns=2)
    refused = [c for c in ledger(tmp_path) if c.refused == "budget"]
    said = (done.stdout + done.stderr)
    report(exit=done.returncode, refused_calls=len(refused), seconds=round(seconds, 1), says_budget="budget" in said,
           result=str(stream.result.get("result", ""))[:160])
    assert refused and all(c.status == 402 for c in refused) and len(ledger(tmp_path)) == 1 + len(refused)
    assert len(refused) <= 3, "the harness does not retry a 402 again and again"
    assert "budget" in said and seconds < 120
