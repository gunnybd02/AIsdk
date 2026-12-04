"""Several agents with scripted models: the delegate tool, children in parallel, what they see, structured answers, money that
counts in the parent's budget and is shared fairly between children running at once, depth and parallel limits, failures, and
the cache key and marks of each child."""
import asyncio
import json
import time

import pytest

from aisdk.contract import Budget, MultiAgentConfig, OutputConfig, SubagentConfig, Usage
from aisdk.contract.errors import ConfigError, ToolError
from aisdk.contract.events import RunResult
from aisdk.core import Agent, function_tool
from aisdk.core.subagents import DEPTH, PURSE, DelegateTool, Purse, Subagent, build_children, cache_key_of
from aisdk.testkit import FakeClock, FakeModel, text_response, tool_call_response


def usage(cost=None, tokens=10):
    return Usage(input_tokens=tokens, output_tokens=5, cost_usd=cost)


def team(parent_script, children, *, limits=None, budget=None, tools=(), parent_model="boss/x"):
    """A parent and its children; ``children`` maps a name to (script, extra config)."""
    parent = FakeModel(parent_script, provider_id="boss")
    kids = {name: FakeModel(script, provider_id=f"kid{i}") for i, (name, (script, _)) in enumerate(children.items())}
    configs = [SubagentConfig(name=name, description=f"the {name}", model=f"kid{i}/{extra.pop('family', 'x')}", **extra)
               for i, (name, (_, extra)) in enumerate(children.items())]
    delegate = build_children(configs, limits=limits or MultiAgentConfig(), parent_model=parent_model,
                              providers=[parent, *kids.values()], tools={t.spec.name: t for t in tools})
    agent = Agent(model=parent_model, providers=[parent, *kids.values()], tools=[*tools, delegate], budget=budget)
    return agent, parent, kids, delegate


def give(*calls):
    return tool_call_response(*(("delegate", c) for c in calls))


def kinds(result, kind):
    return [e for e in result.events if e.type == kind]


# ---------------------------------------------------------------- giving work and gathering it


def test_the_parent_gives_work_to_two_children_at_once_and_gathers_their_answers():
    agent, parent, kids, _ = team(
        [give({"agent": "researcher", "task": "find the total"}, {"agent": "writer", "task": "draft a note", "context": "total is 9"}),
         text_response("done")],
        {"researcher": ([text_response("the total is 9")], {}), "writer": ([text_response("Dear customer, 9.")], {})})
    result = agent.run_sync("handle the invoice")
    assert result.stop == "completed" and result.text == "done"
    answers = [p.content for p in parent.requests[1].messages[-1].content]
    assert answers == ["the total is 9", "Dear customer, 9."]
    seen = kids["writer"].requests[0].messages
    assert len(seen) == 1 and seen[0].text == "draft a note\n\nContext:\ntotal is 9", "a child sees only its task and context"
    assert kids["researcher"].requests[0].messages[0].text == "find the total"
    started, finished = kinds(result, "subagent_started"), kinds(result, "subagent_finished")
    assert sorted(e.name for e in started) == ["researcher", "writer"] and all(e.depth == 1 for e in started)
    assert {e.call_id for e in started} == {"call_1", "call_2"} == {e.call_id for e in finished}
    assert all(e.stop == "completed" and e.steps == 1 and e.usage.input_tokens == 10 for e in finished)
    assert result.usage.input_tokens == 40, "two parent calls and two children"


def test_children_in_one_reply_run_at_the_same_time():
    agent, _, kids, _ = team([give({"agent": "a", "task": "x"}, {"agent": "b", "task": "y"}), text_response("ok")],
                             {"a": ([text_response("1")], {}), "b": ([text_response("2")], {})})
    for kid in kids.values():
        kid._delay_s = 0.3
    started = time.monotonic()
    agent.run_sync("go")
    assert time.monotonic() - started < 0.55


def test_max_parallel_makes_children_wait_their_turn():
    agent, _, kids, _ = team([give({"agent": "a", "task": "x"}, {"agent": "b", "task": "y"}), text_response("ok")],
                             {"a": ([text_response("1")], {}), "b": ([text_response("2")], {})},
                             limits=MultiAgentConfig(max_parallel=1))
    for kid in kids.values():
        kid._delay_s = 0.25
    started = time.monotonic()
    agent.run_sync("go")
    assert time.monotonic() - started >= 0.5


def test_a_child_with_an_output_schema_gives_json_data():
    schema = {"type": "object", "required": ["total"], "properties": {"total": {"type": "number"}}}
    agent, parent, kids, _ = team([give({"agent": "extractor", "task": "extract"}), text_response("ok")],
                                  {"extractor": ([tool_call_response(("final_result", {"total": 9.5}))],
                                                 {"output": OutputConfig(json_schema=schema)})})
    agent.run_sync("go")
    assert json.loads(parent.requests[1].messages[-1].content[0].content) == {"total": 9.5}
    assert [t.name for t in kids["extractor"].requests[0].tools] == ["final_result"]


def test_a_child_gets_only_the_tools_its_definition_names():
    @function_tool
    def lookup(q: str) -> str:
        """Look something up."""
        return "found"

    @function_tool
    def delete_all() -> str:
        """Dangerous."""
        return "gone"

    agent, _, kids, _ = team([give({"agent": "r", "task": "x"}), text_response("ok")],
                             {"r": ([tool_call_response(("lookup", {"q": "a"})), text_response("found it")], {"tools": ("lookup",)})},
                             tools=[lookup, delete_all])
    agent.run_sync("go")
    assert [t.name for t in kids["r"].requests[0].tools] == ["lookup"]
    with pytest.raises(ConfigError, match="no tool named nope"):
        team([], {"r": ([], {"tools": ("nope",)})})


def test_a_child_is_timed_with_the_clock_it_is_given_not_the_system_clock():
    clock = FakeClock()

    @function_tool
    def slow_lookup(q: str) -> str:
        """Takes a while."""
        clock.advance(2.5)
        return "found"

    parent = FakeModel([give({"agent": "r", "task": "x"}), text_response("ok")], provider_id="boss")
    kid = FakeModel([tool_call_response(("slow_lookup", {"q": "a"})), text_response("found it")], provider_id="kid")
    delegate = build_children([SubagentConfig(name="r", description="the r", model="kid/x", tools=("slow_lookup",))],
                              limits=MultiAgentConfig(), parent_model="boss/x", providers=[parent, kid],
                              tools={"slow_lookup": slow_lookup}, clock=clock)
    assert delegate.clock is clock
    result = Agent(model="boss/x", providers=[parent, kid], tools=[delegate], clock=clock).run_sync("go")
    assert [e.seconds for e in kinds(result, "subagent_finished")] == [2.5]


def test_the_tool_is_one_definition_naming_every_child():
    _, _, _, delegate = team([], {"researcher": ([], {}), "writer": ([], {})})
    spec = delegate.spec
    assert spec.name == "delegate" and spec.input_schema["properties"]["agent"]["enum"] == ["researcher", "writer"]
    assert "- researcher: the researcher" in spec.description and spec.input_schema["required"] == ["agent", "task"]


def test_an_unknown_agent_an_empty_task_and_a_failing_child_are_errors_the_parent_reads():
    agent, parent, _, _ = team(
        [give({"agent": "ghost", "task": "x"}, {"agent": "r", "task": " "}, {"agent": "r", "task": "boom"}), text_response("ok")],
        {"r": ([RuntimeError("model down")], {})})
    result = agent.run_sync("go")
    errors = [(p.is_error, p.content) for p in parent.requests[1].messages[-1].content]
    assert errors[0][0] and "there is no agent 'ghost'" in errors[0][1]
    assert errors[1][0] and "the task is empty" in errors[1][1]
    assert errors[2][0] and "r stopped (error)" in errors[2][1] and result.stop == "completed"


# ---------------------------------------------------------------- money


def test_what_children_spend_counts_in_the_parent_s_usage_and_budget():
    def run(max_usd):
        give_twice = give({"agent": "a", "task": "x"}, {"agent": "b", "task": "y"}).model_copy(update={"usage": usage(0.001)})
        agent, parent, _, _ = team([give_twice, text_response("done", usage=usage(0.001))],
                                   {"a": ([text_response("1", usage=usage(0.03))], {}), "b": ([text_response("2", usage=usage(0.03))], {})},
                                   budget=Budget(max_usd=max_usd))
        return agent.run_sync("go"), parent

    stopped, parent = run(0.05)
    assert stopped.stop == "budget" and stopped.usage.cost_usd == pytest.approx(0.061) and len(parent.requests) == 1
    assert kinds(stopped, "budget_exceeded")[0].kind == "usd"
    enough, parent = run(0.1)
    assert enough.stop == "completed" and enough.usage.cost_usd == pytest.approx(0.062) and len(parent.requests) == 2


def test_children_running_at_once_share_what_the_parent_has_left():
    purse = Purse(max_usd=0.05, spent=0.0)
    assert purse.hold(0.04) == 0.04 and purse.hold(0.04) == pytest.approx(0.01)
    with pytest.raises(ToolError, match="budget of \\$0.0500 is spent"):
        purse.hold(0.01)
    purse.settle(0.04, 0.015)
    assert purse.held == pytest.approx(0.01) and purse.spent == pytest.approx(0.015)
    assert Purse().hold(0.2) == 0.2 and Purse().hold(None) is None, "no parent cap: the child's own"
    three = Purse(max_usd=0.09, waiting=3)
    assert three.hold(None) == pytest.approx(0.03), "children of one reply split what is left"


def test_siblings_without_limits_of_their_own_both_run_on_a_fair_share():
    captured = {}

    class Recording(Stub):
        async def run(self, prompt, *, output=None, budget=None):
            captured[prompt] = budget.max_usd
            await asyncio.sleep(0.02)  # a real child takes a while: both hold their share at the same time
            return await super().run(prompt, output=output, budget=budget)

    tool = DelegateTool(children={"s": Subagent(SubagentConfig(name="s", description="d"), Recording())})

    async def batch():
        token = PURSE.set(Purse(max_usd=0.05, spent=0.01))
        try:
            return await asyncio.gather(tool.call({"agent": "s", "task": "a"}), tool.call({"agent": "s", "task": "b"}))
        finally:
            PURSE.reset(token)

    assert asyncio.run(batch()) == ["ok", "ok"]
    assert captured == {"a": pytest.approx(0.02), "b": pytest.approx(0.02)}


class Stub:
    model = "stub/x"

    def __init__(self, cost=0.0):
        self.budgets, self.cost = [], cost

    async def run(self, prompt, *, output=None, budget=None):
        self.budgets.append(budget)
        return RunResult(run_id="r", stop="completed", text="ok", usage=Usage(cost_usd=self.cost), steps=1, messages=(), events=())


def test_a_child_call_is_capped_by_its_own_limit_and_by_what_the_parent_has_left():
    stub = Stub(cost=0.004)
    tool = DelegateTool(children={"s": Subagent(SubagentConfig(name="s", description="d", max_usd=0.02, max_steps=3), stub)})

    async def call(spent):
        token = PURSE.set(Purse(max_usd=0.05, spent=spent))
        try:
            return await tool.call({"agent": "s", "task": "t"})
        finally:
            PURSE.reset(token)

    asyncio.run(call(0.0))
    asyncio.run(call(0.045))
    assert stub.budgets[0] == Budget(max_steps=3, max_usd=0.02) and stub.budgets[1].max_usd == pytest.approx(0.005)
    with pytest.raises(ToolError, match="spent"):
        asyncio.run(call(0.05))


def test_children_cannot_delegate_unless_the_depth_allows_and_then_they_get_the_tool():
    stub = Stub()
    shallow = DelegateTool(children={"s": Subagent(SubagentConfig(name="s", description="d"), stub)})
    token = DEPTH.set(1)
    try:
        with pytest.raises(ToolError, match="1 level"):
            asyncio.run(shallow.call({"agent": "s", "task": "t"}))
    finally:
        DEPTH.reset(token)
    _, _, kids, deep = team([], {"a": ([text_response("x")], {})}, limits=MultiAgentConfig(max_depth=2))
    assert deep in deep.children["a"].agent._runner._tools.values()
    _, _, _, flat = team([], {"a": ([], {})})
    assert flat.spec.name not in flat.children["a"].agent._runner._tools


# ---------------------------------------------------------------- cache


def test_every_call_of_a_child_has_the_same_prefix_and_its_name_as_cache_key():
    agent, _, kids, _ = team([give({"agent": "r", "task": "one"}), give({"agent": "r", "task": "two"}), text_response("ok")],
                             {"r": ([text_response("1"), text_response("2")], {"family": "claude-x", "system": "You research."})})
    agent.run_sync("go")
    first, second = kids["r"].requests
    assert first.cache_key == second.cache_key == cache_key_of("r") == "subagent:r"
    assert first.system == second.system and first.system[-1].cache_breakpoint, "Claude's family gets its mark"
    assert first.tools == second.tools


def test_cache_none_sends_neither_marks_nor_key():
    agent, _, kids, _ = team([give({"agent": "once", "task": "x"}), text_response("ok")],
                             {"once": ([text_response("1")], {"family": "claude-x", "system": "s", "cache": "none"})})
    agent.run_sync("go")
    (request,) = kids["once"].requests
    assert request.cache_key is None and not any(p.cache_breakpoint for p in request.system)
