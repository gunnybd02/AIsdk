"""The budget: each cap stops a run that would otherwise go on."""
import asyncio

import pytest

from aisdk.contract import Budget, RunResult, Usage
from aisdk.contract.events import BudgetExceeded
from aisdk.core import Agent, function_tool
from aisdk.core.budget import BudgetHit, check_budget
from aisdk.testkit import FakeClock, FakeModel, text_response, tool_call_response


# --- the pure check ------------------------------------------------------------------------------------------------
def test_no_cap_means_no_hit():
    assert check_budget(Budget(max_steps=None), steps=999, usage=Usage(input_tokens=10**9, cost_usd=99.0), elapsed=1e9) is None


def test_the_steps_cap_is_reached_when_the_calls_made_equal_it():
    budget = Budget(max_steps=3)
    assert check_budget(budget, steps=2, usage=Usage.zero(), elapsed=0) is None
    assert check_budget(budget, steps=3, usage=Usage.zero(), elapsed=0) == BudgetHit("steps", 3, 3)


def test_the_tokens_cap_counts_input_and_output():
    budget = Budget(max_steps=None, max_tokens=100)
    assert check_budget(budget, steps=1, usage=Usage(input_tokens=60, output_tokens=39), elapsed=0) is None
    assert check_budget(budget, steps=1, usage=Usage(input_tokens=60, output_tokens=40), elapsed=0) == BudgetHit("tokens", 100, 100)


def test_the_seconds_cap_looks_at_the_time_since_the_start():
    budget = Budget(max_steps=None, max_seconds=5)
    assert check_budget(budget, steps=1, usage=Usage.zero(), elapsed=4.9) is None
    assert check_budget(budget, steps=1, usage=Usage.zero(), elapsed=5.0) == BudgetHit("seconds", 5, 5.0)


def test_the_cost_cap_counts_a_known_cost_and_stops_on_an_unknown_one():
    budget = Budget(max_steps=None, max_usd=0.5)
    assert check_budget(budget, steps=1, usage=Usage(cost_usd=0.49), elapsed=0) is None
    assert check_budget(budget, steps=1, usage=Usage(cost_usd=0.5), elapsed=0) == BudgetHit("usd", 0.5, 0.5)
    assert check_budget(budget, steps=1, usage=Usage(cost_usd=None), elapsed=0) == BudgetHit("usd", 0.5, None)
    assert check_budget(Budget(max_steps=None), steps=1, usage=Usage(cost_usd=None), elapsed=0) is None


def test_when_several_caps_are_reached_the_first_in_order_is_reported():
    budget = Budget(max_steps=1, max_tokens=1, max_seconds=1, max_usd=1)
    hit = check_budget(budget, steps=5, usage=Usage(input_tokens=9, cost_usd=9.0), elapsed=9)
    assert hit.kind == "steps"


# --- through a run -------------------------------------------------------------------------------------------------
def build(script, budget, clock=None, on_ping=None):
    calls = []

    @function_tool
    def ping() -> str:
        """Ping."""
        calls.append(1)
        if on_ping:
            on_ping()
        return "pong"

    model = FakeModel(script)
    agent = Agent(model="fake/x", providers=[model], tools=[ping], budget=budget, clock=clock)
    return agent, model, calls


def hits(result: RunResult) -> list[BudgetExceeded]:
    return [e for e in result.events if isinstance(e, BudgetExceeded)]


def asking(n, usage=None, text=""):
    return [tool_call_response(("ping", {}), usage=usage, text=text) for _ in range(n)]


def test_the_steps_cap_stops_before_the_tools_of_the_last_allowed_call_run():
    agent, model, calls = build(asking(5, text="working"), Budget(max_steps=2))
    result = agent.run_sync("go")
    assert result.stop == "budget"
    assert model.calls == 2 and len(calls) == 1
    (hit,) = hits(result)
    assert (hit.kind, hit.limit, hit.used) == ("steps", 2, 2)
    assert result.events[-1].type == "run_finished" and result.events[-1].stop == "budget"
    assert result.text == "working", "the text said so far is kept"


def test_the_tokens_cap_stops_the_run():
    agent, model, _ = build(asking(5, usage=Usage(input_tokens=10, output_tokens=5)), Budget(max_steps=None, max_tokens=20))
    result = agent.run_sync("go")
    assert result.stop == "budget" and model.calls == 2
    assert (hits(result)[0].kind, hits(result)[0].used) == ("tokens", 30)


def test_the_seconds_cap_stops_the_run_when_the_tools_took_too_long():
    clock = FakeClock()
    agent, model, calls = build(asking(5), Budget(max_steps=None, max_seconds=5), clock=clock,
                                on_ping=lambda: clock.advance(10))
    result = agent.run_sync("go")
    assert result.stop == "budget" and model.calls == 1 and len(calls) == 1
    assert hits(result)[0].kind == "seconds"


def test_the_cost_cap_stops_the_run():
    agent, model, _ = build(asking(5, usage=Usage(input_tokens=1, cost_usd=0.3)), Budget(max_steps=None, max_usd=0.5))
    result = agent.run_sync("go")
    assert result.stop == "budget" and model.calls == 2
    assert hits(result)[0].kind == "usd" and hits(result)[0].used == pytest.approx(0.6)
    assert result.usage.cost_usd == pytest.approx(0.6)


def test_a_cost_cap_with_no_known_cost_stops_the_run_rather_than_be_ignored():
    agent, model, calls = build(asking(5, usage=Usage(input_tokens=1)), Budget(max_steps=None, max_usd=1.0))
    result = agent.run_sync("go")
    assert result.stop == "budget" and model.calls == 1 and calls == []
    assert hits(result)[0].used is None


def test_a_run_that_finishes_on_its_own_is_not_over_budget_even_at_the_cap():
    model = FakeModel([text_response("done")])
    result = Agent(model="fake/x", providers=[model], budget=Budget(max_steps=1)).run_sync("go")
    assert result.stop == "completed" and hits(result) == []


def test_the_default_budget_never_lets_a_run_loop_forever():
    agent, model, _ = build(asking(100), Budget())
    result = agent.run_sync("go")
    assert result.stop == "budget" and model.calls == 25
