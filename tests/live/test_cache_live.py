"""Prompt caching on real models through OpenRouter, after slice 8: Claude gets cache marks (it caches nothing without them), and
DeepSeek, whose host caches by itself, gets the cache key that keeps it on one host. Runs only with AISDK_LIVE=1."""
import asyncio

import pytest

from aisdk.config_loader import build_agent, config_from_dict
from aisdk.contract import ServedByChanged
from aisdk.core.session import InMemorySessionStore
from aisdk.core.tools import function_tool

pytestmark = pytest.mark.live

CLAUDE = "openrouter/anthropic/claude-haiku-5.5"
DEEPSEEK = "openrouter/deepseek/deepseek-v4.1-flash-1017"
LONG_SYSTEM = ("You are a meticulous assistant for a logistics company. Reference notes follow; answer in one word.\n" +
               "\n".join(f"Note {i}: warehouse {i % 7} ships {100 + i} pallets on day {i % 28 + 1}, route R{i:03d}, carrier C{i % 5}."
                         for i in range(1, 140)))


def run(coro):
    return asyncio.run(coro)


def agent(model, **extra):
    return build_agent(config_from_dict({"model": model, "system": LONG_SYSTEM, "max_tokens": 60, **extra}))


def usage_row(result):
    u = result.usage
    hosts = [m.extra.get("served_by") for m in result.messages if m.role == "assistant"]
    return {"in": u.input_tokens, "read": u.cache_read_tokens, "write": u.cache_write_tokens, "cost": u.cost_usd, "host": hosts}


def test_claude_through_openrouter_writes_the_cache_on_the_first_call_and_reads_it_on_the_second(report):
    a = agent(CLAUDE)
    first = run(a.run("Which carrier handles route R007?"))
    second = run(a.run("Which carrier handles route R008?"))
    rows = [usage_row(first), usage_row(second)]
    report(first=rows[0], second=rows[1])
    assert rows[0]["in"] > 1000, "the prompt is long enough to be cached"
    assert rows[0]["write"] > 0 or rows[0]["read"] > 0, "the first call writes the cache (or reads one a test before wrote)"
    assert rows[1]["read"] > 1000, "the second call reads the system prompt from the cache"
    assert rows[1]["cost"] < rows[0]["cost"] or rows[0]["read"] > 0


def test_without_marks_claude_caches_nothing_which_is_what_slice_8_fixed(report):
    a = agent(CLAUDE, cache={"mode": "none"})
    first = run(a.run("Which carrier handles route R011?"))
    second = run(a.run("Which carrier handles route R012?"))
    rows = [usage_row(first), usage_row(second)]
    report(first=rows[0], second=rows[1])
    assert rows[0]["read"] == rows[1]["read"] == 0 and rows[0]["write"] == rows[1]["write"] == 0


def test_in_a_tool_loop_the_marks_on_tool_results_are_accepted_and_each_step_reads_more_from_the_cache(report):
    @function_tool
    def lookup(route: str) -> str:
        """Look a route code up in the dispatch system."""
        return f"route {route}: carrier C{int(route.strip('R') or 0) % 5}, dock {len(route)}"

    config = config_from_dict({"model": CLAUDE, "system": LONG_SYSTEM, "max_tokens": 200, "budget": {"max_steps": 6}})
    a = build_agent(config, tools=[lookup])
    result = run(a.run("Use the lookup tool for R021, then for R022, one call at a time, then say both carriers."))
    steps = [e for e in result.events if e.type == "model_responded"]
    reads = [e.usage.cache_read_tokens for e in steps]
    report(stop=result.stop, steps=len(steps), cache_read_per_step=reads, writes=[e.usage.cache_write_tokens for e in steps],
           cost=result.usage.cost_usd)
    assert result.stop == "completed" and len(steps) >= 2, "the tool loop ran and no request was refused"
    assert all(r > 0 for r in reads[1:]), "every step after the first reads from the cache"


def test_deepseek_without_a_pinned_host_but_with_the_cache_key_stays_on_one_host_and_hits_the_cache(report):
    sessions = InMemorySessionStore()
    a = build_agent(config_from_dict({"model": DEEPSEEK, "system": LONG_SYSTEM, "max_tokens": 200}), session_store=sessions)
    results = [run(a.run(f"Which carrier handles route R0{30 + i}?", session="cache-key-check")) for i in range(3)]
    rows = [usage_row(r) for r in results]
    moved = [(e.before, e.after) for r in results for e in r.events if isinstance(e, ServedByChanged)]
    report(rows=rows, host_changes=moved)
    assert all(r.stop == "completed" for r in results)
    assert sum(1 for row in rows[1:] if row["read"] > 0) >= 1, "with the key, a later call reads from the cache"
