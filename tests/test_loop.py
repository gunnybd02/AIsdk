"""The loop: the pure step function, and a whole run through the agent."""
import asyncio
import time
from dataclasses import FrozenInstanceError

import pytest

from aisdk.contract import Budget, Message, ToolResultPart, Usage
from aisdk.core import Agent, function_tool
from aisdk.core.loop import (
    CallModel, Cancelled, Failed, Finish, ModelReturned, RunState, RunTools, Start, ToolsReturned, step,
)
from aisdk.testkit import FakeModel, text_response, tool_call_response

BUDGET = Budget()


def started(text="hi", budget=BUDGET):
    return step(RunState(), Start(task=(Message.user(text),), now=100.0), budget=budget)


# --- the pure function ---------------------------------------------------------------------------------------------
def test_start_asks_for_the_first_model_call():
    state, effects = started("hello")
    assert effects == [CallModel(step=1)]
    assert [m.text for m in state.messages] == ["hello"]
    assert state.started_at == 100.0 and state.steps == 0 and not state.done


def test_an_answer_with_no_tool_call_ends_the_run():
    state, _ = started()
    state, effects = step(state, ModelReturned(text_response("hello", usage=Usage(input_tokens=7, output_tokens=2)), now=101.0), budget=BUDGET)
    assert effects == [Finish(stop="completed", text="hello")]
    assert state.done and state.steps == 1
    assert state.usage.total_tokens == 9 and state.usage.cost_usd is None
    assert [m.role for m in state.messages] == ["user", "assistant"]


def test_an_answer_with_tool_calls_asks_for_the_tools_then_for_another_model_call():
    state, _ = started()
    asking = tool_call_response(("a", {"x": 1}), ("b", {}))
    state, effects = step(state, ModelReturned(asking, now=101.0), budget=BUDGET)
    assert len(effects) == 1 and isinstance(effects[0], RunTools)
    assert [c.name for c in effects[0].calls] == ["a", "b"]
    results = (ToolResultPart(call_id="call_1", content="one"), ToolResultPart(call_id="call_2", content="two", is_error=True))
    state, effects = step(state, ToolsReturned(results=results, now=102.0), budget=BUDGET)
    assert effects == [CallModel(step=2)]
    last = state.messages[-1]
    assert last.role == "user" and last.content == results


def test_cancel_and_failure_end_the_run_with_the_text_so_far():
    state, _ = started()
    state, _ = step(state, ModelReturned(tool_call_response(("a", {}), text="thinking"), now=101.0), budget=BUDGET)
    cancelled, effects = step(state, Cancelled(), budget=BUDGET)
    assert effects == [Finish(stop="cancelled", text="thinking")] and cancelled.done
    failed, effects = step(state, Failed(error="ServerError: down"), budget=BUDGET)
    assert effects == [Finish(stop="error", text="thinking", error="ServerError: down")] and failed.done


def test_a_cap_stops_the_run_where_it_would_go_on():
    state, _ = started(budget=Budget(max_steps=1))
    state, effects = step(state, ModelReturned(tool_call_response(("a", {})), now=101.0), budget=Budget(max_steps=1))
    assert effects[0].stop == "budget" and effects[0].hit.kind == "steps"
    state, _ = started(budget=Budget(max_steps=None, max_seconds=5))
    state, effects = step(state, ToolsReturned(results=(), now=106.0), budget=Budget(max_steps=None, max_seconds=5))
    assert effects[0].stop == "budget" and effects[0].hit.kind == "seconds"


def test_a_finished_run_ignores_any_further_input():
    state, _ = started()
    state, _ = step(state, Cancelled(), budget=BUDGET)
    again, effects = step(state, ModelReturned(text_response("late"), now=1.0), budget=BUDGET)
    assert effects == [] and again == state


def test_the_step_function_is_pure_and_the_state_cannot_be_changed():
    state, _ = started()
    before = state
    first = step(state, ModelReturned(text_response("x"), now=1.0), budget=BUDGET)
    second = step(state, ModelReturned(text_response("x"), now=1.0), budget=BUDGET)
    assert first == second and state == before
    with pytest.raises(FrozenInstanceError):
        state.steps = 5


def test_an_input_the_loop_does_not_know_is_refused():
    state, _ = started()
    with pytest.raises(TypeError):
        step(state, object(), budget=BUDGET)  # type: ignore[arg-type]


# --- through the agent ---------------------------------------------------------------------------------------------
def test_the_run_ends_when_the_model_answers_without_asking_for_a_tool():
    model = FakeModel([text_response("hello there")])
    result = Agent(model="fake/x", providers=[model]).run_sync("hi")
    assert (result.stop, result.text, result.steps) == ("completed", "hello there", 1)
    assert model.calls == 1


@function_tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b


def test_a_tool_call_runs_the_tool_and_the_model_is_called_again_with_the_result():
    model = FakeModel([tool_call_response(("add", {"a": 1, "b": 2})), text_response("it is 3")])
    result = Agent(model="fake/x", providers=[model], tools=[add], system="be brief").run_sync("1+2?")
    assert result.text == "it is 3" and result.steps == 2
    first, second = model.requests
    assert [t.name for t in first.tools] == ["add"] and first.system[0].text == "be brief"
    assert [m.role for m in second.messages] == ["user", "assistant", "user"]
    part = second.messages[2].content[0]
    assert isinstance(part, ToolResultPart) and (part.call_id, part.content, part.is_error) == ("call_1", "3", False)


def test_a_tool_that_fails_or_gets_bad_arguments_or_does_not_exist_is_reported_to_the_model_and_the_run_goes_on():
    @function_tool
    def boom(x: int) -> str:
        """Fails."""
        raise ValueError("kaput")

    model = FakeModel([
        tool_call_response(("boom", {"x": 1}), ("add", {"a": "x", "b": 1}), ("missing", {})),
        text_response("I will stop here"),
    ])
    result = Agent(model="fake/x", providers=[model], tools=[boom, add]).run_sync("go")
    assert result.stop == "completed" and result.text == "I will stop here"
    parts = model.requests[1].messages[2].content
    assert [p.is_error for p in parts] == [True, True, True]
    assert "boom failed: ValueError: kaput" in parts[0].content
    assert "invalid arguments for add" in parts[1].content
    assert parts[2].content == "unknown tool: missing"
    assert [p.call_id for p in parts] == ["call_1", "call_2", "call_3"]


def test_several_tool_calls_in_one_turn_run_at_the_same_time_and_the_results_keep_the_order_of_the_calls():
    order = []

    @function_tool
    async def slow() -> str:
        """Slow."""
        await asyncio.sleep(0.15)
        order.append("slow")
        return "slow-result"

    @function_tool
    async def fast() -> str:
        """Fast."""
        await asyncio.sleep(0.02)
        order.append("fast")
        return "fast-result"

    model = FakeModel([tool_call_response(("slow", {}), ("fast", {})), text_response("done")])
    started_at = time.monotonic()
    result = Agent(model="fake/x", providers=[model], tools=[slow, fast]).run_sync("go")
    elapsed = time.monotonic() - started_at
    assert order == ["fast", "slow"], "the fast one finished first"
    assert elapsed < 0.28, f"the two tools did not overlap ({elapsed:.2f}s)"
    parts = model.requests[1].messages[2].content
    assert [p.content for p in parts] == ["slow-result", "fast-result"], "results keep the order of the calls"
    returned = [e.name for e in result.events if e.type == "tool_returned"]
    assert returned == ["fast", "slow"], "events come out in the order the tools finished"
