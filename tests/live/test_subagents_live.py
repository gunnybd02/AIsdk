"""Several agents on real models through OpenRouter, and Claude Code's own subagents through the gateway. The point is the bill:
what children cost, what a stable cache key per child saves, when caching a child does not pay, and whether the gateway's ledger
tells a harness's subagents apart. Runs only with AISDK_LIVE=1 (and Claude Code installed for the last case)."""
import asyncio
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from aisdk.config_loader import build_agent, config_from_dict, gateway_config_from_dict
from aisdk.contract import Budget, MultiAgentConfig, SubagentConfig
from aisdk.core import function_tool
from aisdk.core.gateway import read_ledger, summarize_agents
from aisdk.core.subagents import build_children
from aisdk.gateway import Gateway
from aisdk.registry import Registry

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
import cc_replay as cr  # noqa: E402

pytestmark = pytest.mark.live
REPO = Path(__file__).resolve().parents[2]
DEEPSEEK = "openrouter/deepseek/deepseek-v4.1-flash-1017"
CLAUDE = "openrouter/anthropic/claude-haiku-5.5"
LONG_SYSTEM = ("You answer questions about a logistics company from its notes, in one short line.\n" +
               "\n".join(f"Note {i}: warehouse {i % 7} ships {100 + i} pallets on day {i % 28 + 1}, route R{i:03d}, carrier C{i % 5}."
                         for i in range(1, 140)))
STOCK = {"tea": 42, "coffee": 7, "cocoa": 0}
PRICES = {"tea": 3.5, "coffee": 9.0, "cocoa": 6.25}


@function_tool
def stock(item: str) -> str:
    """How many units of an item are in stock."""
    return str(STOCK.get(item.lower().strip(), "unknown item"))


@function_tool
def price(item: str) -> str:
    """The unit price of an item in USD."""
    return str(PRICES.get(item.lower().strip(), "unknown item"))


def test_a_parent_gives_two_children_work_at_once_and_pays_for_them(report):
    config = config_from_dict({
        "model": DEEPSEEK, "max_tokens": 1500, "budget": {"max_usd": 0.05, "max_steps": 6},
        "system": "You coordinate. Use the delegate tool to give the stock question to stocker and the price question to pricer, "
                  "both in one reply, then answer in one line.",
        "subagents": [{"name": "stocker", "description": "Knows how many units are in stock.", "tools": ["stock"],
                       "system": "Answer with the number of units, using the stock tool.", "max_usd": 0.01},
                      {"name": "pricer", "description": "Knows the unit price of items.", "tools": ["price"],
                       "system": "Answer with the unit price, using the price tool.", "max_usd": 0.01}]})
    agent = build_agent(config, tools=[stock, price])
    result = asyncio.run(agent.run("How many coffee units are in stock, and what does one cost?"))
    finished = [e for e in result.events if e.type == "subagent_finished"]
    started = [e for e in result.events if e.type == "subagent_started"]
    children = sum(e.usage.cost_usd or 0 for e in finished)
    report(stop=result.stop, children=[(e.name, e.stop, e.steps, round(e.usage.cost_usd or 0, 6), e.seconds) for e in finished],
           children_cost=round(children, 6), total=round(result.usage.cost_usd or 0, 6), answer=result.text[:120])
    assert result.stop == "completed" and sorted(e.name for e in finished) == ["pricer", "stocker"]
    assert all(e.stop == "completed" for e in finished) and "7" in result.text and "9" in result.text
    assert result.usage.cost_usd >= children > 0, "the children's cost is in the parent's"
    assert len({e.call_id for e in started}) == 2


def child_calls(model, *, cache, key_by_name, times):
    """Call one child ``times`` times through the delegate tool; give back each call's usage."""
    registry = Registry()
    providers = [registry.create("openrouter", None)]
    config = SubagentConfig(name="notes", description="Answers from the notes.", model=model, system=LONG_SYSTEM, cache=cache,
                            max_steps=2, max_tokens=60)
    delegate = build_children([config], limits=MultiAgentConfig(), parent_model=model, providers=providers, tools={})
    child = delegate.children["notes"].agent
    usages = []
    for i in range(times):
        if not key_by_name:
            child._runner._session_id = None  # the default of a plain agent: a new key per run
        result = asyncio.run(delegate.children["notes"].agent.run(f"Which carrier handles route R{40 + i:03d}?",
                                                                    budget=Budget(max_steps=2)))
        hosts = [m.extra.get("served_by") for m in result.messages if m.role == "assistant"]
        usages.append({"read": result.usage.cache_read_tokens, "write": result.usage.cache_write_tokens,
                       "cost": round(result.usage.cost_usd or 0, 8), "host": hosts[-1] if hosts else None})
    return usages


def test_claude_children_cache_pays_from_the_second_call_and_costs_more_when_called_once(report):
    cached = child_calls(CLAUDE, cache="auto", key_by_name=True, times=4)
    plain = child_calls(CLAUDE, cache="none", key_by_name=True, times=4)
    report(cached=cached, plain=plain, cached_total=round(sum(u["cost"] for u in cached), 6),
           plain_total=round(sum(u["cost"] for u in plain), 6))
    assert cached[0]["write"] > 1000 or cached[0]["read"] > 1000
    assert all(u["read"] > 1000 for u in cached[1:]), "every later call of the child reads its prefix from the cache"
    assert all(u["read"] == 0 and u["write"] == 0 for u in plain)
    assert sum(u["cost"] for u in cached) < sum(u["cost"] for u in plain), "over four calls the cache pays"
    if cached[0]["read"] == 0:
        assert cached[0]["cost"] > plain[0]["cost"], "called once, writing the cache costs more than not caching"


def test_deepseek_children_with_a_key_per_child_and_with_a_new_key_per_call(report):
    by_name = child_calls(DEEPSEEK, cache="auto", key_by_name=True, times=4)
    per_call = child_calls(DEEPSEEK, cache="auto", key_by_name=False, times=4)
    report(by_name=by_name, per_call=per_call, by_name_total=round(sum(u["cost"] for u in by_name), 6),
           per_call_total=round(sum(u["cost"] for u in per_call), 6),
           by_name_hosts=sorted({u["host"] for u in by_name}), per_call_hosts=sorted({u["host"] for u in per_call}))
    assert sum(1 for u in by_name[1:] if u["read"] > 0) >= 2, "with one key per child, later calls mostly hit the cache"


@pytest.mark.skipif(shutil.which("claude") is None, reason="needs the Claude Code CLI")
def test_claude_code_subagents_through_the_gateway_are_told_apart_in_the_ledger(tmp_path, report):
    work, cfg = Path(tempfile.mkdtemp(prefix="sub-work-")), Path(tempfile.mkdtemp(prefix="sub-cfg-"))
    (work / ".claude" / "agents").mkdir(parents=True)
    shutil.copy(REPO / "examples" / "agents" / "reviewer.md", work / ".claude" / "agents" / "reviewer.md")
    (work / "a.py").write_text("def average(xs):\n    return sum(xs) / len(xs)\n")
    config = gateway_config_from_dict({"listen": "127.0.0.1:0", "ledger": str(tmp_path / "ledger.jsonl"),
                                       "routes": [{"match": "deepseek/", "hosts": ["deepinfra/fp8"]}]})
    command = ["claude", "-p", "Use the reviewer subagent to review a.py, then tell me in one line what it found.",
               "--model", cr.MODEL, "--output-format", "json", "--permission-mode", "acceptEdits",
               "--allowedTools", "Read,Grep,Glob,Task,Agent", "--max-turns", "10"]
    with Gateway(config, environ={}) as gateway:
        done = subprocess.run(command, cwd=work, env=cr.claude_env(work, cfg, base_url=gateway.base_url), capture_output=True,
                              text=True, timeout=600)
    calls = read_ledger((tmp_path / "ledger.jsonl").read_text().splitlines())
    rows = summarize_agents(calls)
    report(exit=done.returncode, agents=[(r.agent, r.calls, round(r.hit_rate or 0, 3), r.cache_write_tokens, round(r.cost_usd, 6))
                                         for r in rows], total=round(sum(r.cost_usd for r in rows), 6), answer=done.stdout[-300:])
    assert done.returncode == 0
    assert len(rows) >= 2, "the main agent and its subagent have different system prompts"
    assert any(r.agent.startswith("You review code") for r in rows), "the subagent is named by its own instructions"
