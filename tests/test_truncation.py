"""Answers cut at ``max_tokens``: the run says so, and the agent may ask the model to go on from where it stopped."""
import asyncio
from typing import get_args

import pytest
from pydantic import TypeAdapter, ValidationError

from aisdk import contract
from aisdk.cli import main as cli
from aisdk.cli.main import main
from aisdk.config_loader import build_agent, config_from_dict, open_agent
from aisdk.contract import (
    AgentConfig, AnswerTruncated, Budget, Event, Message, ModelResponse, ResultStop, RunFinished, RunResult, TextPart,
    ToolCallPart, Usage, export_schemas,
)
from aisdk.core import Agent, function_tool
from aisdk.core.loop import (
    CONTINUE_PROMPT, CallModel, Finish, ModelReturned, RunState, RunTools, Start, ToolsReturned, step,
)
from aisdk.core.runstore import InMemoryRunStore
from aisdk.core.session import InMemorySessionStore
from aisdk.testkit import FakeClock, FakeModel, text_response, tool_call_response

BUDGET = Budget()


def run(coro):
    return asyncio.run(coro)


def cut_response(text: str = "", *calls: tuple[str, dict], output_tokens: int = 5) -> ModelResponse:
    """A scripted answer the provider stopped at ``max_tokens``: the text so far, and maybe half a tool call."""
    parts: list = [TextPart(text=text)] if text else []
    parts += [ToolCallPart(id=f"call_{i}", name=name, arguments=arguments) for i, (name, arguments) in enumerate(calls, 1)]
    return ModelResponse(model="", content=tuple(parts), stop_reason="max_tokens",
                         usage=Usage(input_tokens=10, output_tokens=output_tokens))


def started(text="hi"):
    return step(RunState(), Start(task=(Message.user(text),), now=100.0), budget=BUDGET)


def cuts(result: RunResult) -> list[AnswerTruncated]:
    return [e for e in result.events if isinstance(e, AnswerTruncated)]


# --- the contract ---------------------------------------------------------------------------------------------------
def test_the_result_may_stop_as_truncated_and_the_event_says_which_answer_was_cut():
    assert "truncated" in get_args(ResultStop)
    assert "truncated" not in get_args(RunFinished.model_fields["stop"].annotation), "RunFinished keeps its schema"
    assert "truncated" not in str(export_schemas()["RunFinished"])
    event = AnswerTruncated(step=2, output_tokens=4096, continuing=True)
    assert (event.type, event.step, event.output_tokens, event.continuing) == ("answer_truncated", 2, 4096, True)
    assert TypeAdapter(Event).validate_json(event.model_dump_json()) == event
    assert "AnswerTruncated" in contract.__all__ and contract.AnswerTruncated is AnswerTruncated
    assert "AnswerTruncated" in export_schemas()


def test_a_truncated_result_round_trips():
    result = RunResult(run_id="r", stop="truncated", text="half", usage=Usage(), steps=1, messages=(),
                       events=(AnswerTruncated(step=1, output_tokens=3, continuing=False),))
    assert RunResult.model_validate_json(result.model_dump_json()) == result


def test_the_configuration_says_what_to_do_and_how_many_times():
    config = AgentConfig(model="a/b")
    assert (config.on_max_tokens, config.max_continuations) == ("stop", 2)
    assert AgentConfig(model="a/b", on_max_tokens="continue", max_continuations=0).max_continuations == 0
    with pytest.raises(ValidationError):
        AgentConfig(model="a/b", on_max_tokens="retry")  # type: ignore[arg-type]
    for bad in (-1, 11):
        with pytest.raises(ValidationError):
            AgentConfig(model="a/b", max_continuations=bad)


# --- the loop -------------------------------------------------------------------------------------------------------
def test_a_cut_answer_ends_the_run_as_completed_and_truncated():
    state, _ = started()
    state, effects = step(state, ModelReturned(cut_response("half an ans"), now=101.0), budget=BUDGET)
    assert effects == [Finish(stop="completed", text="half an ans", truncated=True)]
    assert state.done and state.steps == 1 and state.usage.output_tokens == 5
    assert [m.role for m in state.messages] == ["user", "assistant"] and state.messages[-1].text == "half an ans"


def test_a_tool_call_cut_in_the_middle_is_not_run_and_is_taken_out_of_the_message():
    state, _ = started()
    after, effects = step(state, ModelReturned(cut_response("let me look", ("read", {"path": "a"})), now=101.0),
                          budget=BUDGET)
    assert not any(isinstance(e, RunTools) for e in effects)
    assert effects[0].truncated and effects[0].text == "let me look"
    kept = after.messages[-1]
    assert kept.role == "assistant" and kept.text == "let me look" and kept.tool_calls == ()


def test_a_cut_answer_that_is_only_a_tool_call_keeps_an_empty_text():
    state, _ = started()
    after, effects = step(state, ModelReturned(cut_response("", ("read", {"path": "a"})), now=101.0), budget=BUDGET)
    assert after.messages[-1].content == (TextPart(text=""),) and after.messages[-1].tool_calls == ()
    assert effects[0].truncated and effects[0].text == ""


def test_continue_keeps_the_cut_answer_asks_the_model_to_go_on_and_joins_the_chain():
    state, _ = started()
    state, effects = step(state, ModelReturned(cut_response("one "), now=101.0), budget=BUDGET,
                          on_max_tokens="continue")
    assert effects == [CallModel(step=2)]
    assert (state.continuations, state.chain) == (1, ("one ",)) and not state.done
    assert state.messages[-1].role == "user" and state.messages[-1].text == CONTINUE_PROMPT
    assert [m.role for m in state.messages] == ["user", "assistant", "user"]
    assert state.messages[1].text == "one ", "the cut answer stays in the conversation"
    state, effects = step(state, ModelReturned(text_response("two"), now=102.0), budget=BUDGET,
                          on_max_tokens="continue")
    assert effects == [Finish(stop="completed", text="one two")] and not effects[0].truncated


def test_after_the_last_continuation_a_cut_answer_ends_the_run_with_the_whole_chain():
    state, _ = started()
    state, effects = step(state, ModelReturned(cut_response("one "), now=101.0), budget=BUDGET,
                          on_max_tokens="continue", max_continuations=1)
    assert effects == [CallModel(step=2)]
    state, effects = step(state, ModelReturned(cut_response("two"), now=102.0), budget=BUDGET,
                          on_max_tokens="continue", max_continuations=1)
    assert effects == [Finish(stop="completed", text="one two", truncated=True)] and state.done


def test_no_continuation_at_all_behaves_like_stop():
    state, _ = started()
    _, effects = step(state, ModelReturned(cut_response("half"), now=101.0), budget=BUDGET,
                      on_max_tokens="continue", max_continuations=0)
    assert effects == [Finish(stop="completed", text="half", truncated=True)]


def test_the_budget_is_checked_before_a_continuation_and_it_wins_over_truncated():
    state, _ = started()
    _, effects = step(state, ModelReturned(cut_response("half"), now=101.0), budget=Budget(max_steps=1),
                      on_max_tokens="continue")
    assert effects[0].stop == "budget" and effects[0].hit.kind == "steps" and not effects[0].truncated
    assert effects[0].text == "half"


def test_an_answer_that_is_not_cut_starts_the_chain_again():
    state, _ = started()
    state, _ = step(state, ModelReturned(cut_response("one "), now=101.0), budget=BUDGET,
                    on_max_tokens="continue", max_continuations=1)
    state, effects = step(state, ModelReturned(tool_call_response(("a", {})), now=102.0), budget=BUDGET,
                          on_max_tokens="continue", max_continuations=1)
    assert isinstance(effects[0], RunTools) and (state.continuations, state.chain) == (0, ())
    state, effects = step(state, ToolsReturned(results=(), now=103.0), budget=BUDGET)
    assert effects == [CallModel(step=3)]
    state, effects = step(state, ModelReturned(cut_response("two "), now=104.0), budget=BUDGET,
                          on_max_tokens="continue", max_continuations=1)
    assert effects == [CallModel(step=4)], "the count of continuations in a row began again"


# --- through the agent ----------------------------------------------------------------------------------------------
def test_a_cut_answer_ends_the_run_as_truncated_right_before_run_finished():
    model = FakeModel([cut_response("half an answer", output_tokens=7)])
    result = Agent(model="fake/x", providers=[model]).run_sync("hi")
    assert (result.stop, result.text, result.error, result.steps) == ("truncated", "half an answer", None, 1)
    assert [e.type for e in result.events][-3:] == ["model_responded", "answer_truncated", "run_finished"]
    event = result.events[-2]
    assert isinstance(event, AnswerTruncated) and (event.step, event.output_tokens, event.continuing) == (1, 7, False)
    assert isinstance(result.events[-1], RunFinished) and result.events[-1].stop == "completed"
    assert result.events[-1].text == "half an answer"


def test_the_agent_can_ask_the_model_to_go_on_and_the_answer_is_the_whole_chain():
    model = FakeModel([cut_response("one "), cut_response("two "), text_response("three")])
    result = Agent(model="fake/x", providers=[model], on_max_tokens="continue", max_continuations=2).run_sync("go")
    assert (result.stop, result.text, result.steps) == ("completed", "one two three", 3)
    assert model.requests[1].messages[-1].text == CONTINUE_PROMPT
    assert model.requests[1].messages[1].text == "one ", "the cut answer goes back to the model"
    assert [(e.step, e.continuing) for e in cuts(result)] == [(1, True), (2, True)]
    assert result.events[-1].stop == "completed"


def test_when_the_continuations_run_out_the_run_ends_truncated_with_the_whole_chain():
    model = FakeModel([cut_response("one "), cut_response("two "), cut_response("three")])
    result = Agent(model="fake/x", providers=[model], on_max_tokens="continue", max_continuations=2).run_sync("go")
    assert (result.stop, result.text, result.steps) == ("truncated", "one two three", 3)
    assert model.calls == 3 and result.error is None
    assert [(e.step, e.continuing) for e in cuts(result)] == [(1, True), (2, True), (3, False)]
    assert result.events[-1].stop == "completed" and result.events[-2].type == "answer_truncated"


def test_a_tool_call_cut_in_the_middle_is_never_run():
    called = []

    @function_tool
    def add(a: int, b: int) -> int:
        """Add two numbers."""
        called.append((a, b))
        return a + b

    model = FakeModel([cut_response("looking", ("add", {"a": 1, "b": 2}))])
    result = Agent(model="fake/x", providers=[model], tools=[add]).run_sync("1+2?")
    assert called == [] and result.steps == 1 and model.calls == 1
    assert result.stop == "truncated" and result.text == "looking"
    assert result.messages[-1].role == "assistant" and result.messages[-1].tool_calls == ()
    assert not [e for e in result.events if e.type.startswith("tool_")]


def test_a_budget_hit_before_a_continuation_stops_the_run_on_the_budget():
    model = FakeModel([cut_response("half")])
    result = Agent(model="fake/x", providers=[model], budget=Budget(max_steps=1),
                   on_max_tokens="continue").run_sync("go")
    assert (result.stop, result.text, result.steps) == ("budget", "half", 1)
    assert model.calls == 1 and result.events[-1].stop == "budget"


@function_tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b


def test_a_chain_that_ends_with_tool_calls_goes_on_as_usual():
    model = FakeModel([cut_response("one "), tool_call_response(("add", {"a": 1, "b": 2})), text_response("done")])
    result = Agent(model="fake/x", providers=[model], tools=[add], on_max_tokens="continue").run_sync("go")
    assert (result.stop, result.text, result.steps) == ("completed", "done", 3)
    assert model.requests[2].messages[-1].content[0].content == "3", "the tool ran and its result went back"


def test_the_session_saves_the_cut_answer_as_usual():
    sessions = InMemorySessionStore()
    model = FakeModel([cut_response("half")])
    result = run(Agent(model="fake/x", providers=[model], session_store=sessions).run("hi", session="s"))
    saved = run(sessions.load("s"))
    assert result.stop == "truncated" and result.session_id == "s"
    assert saved.messages[-1].text == "half" and saved.messages == result.messages


def test_the_last_checkpoint_of_a_truncated_run_is_finished_and_says_truncated():
    store = InMemoryRunStore(FakeClock())
    model = FakeModel([cut_response("half")])
    result = run(Agent(model="fake/x", providers=[model], run_store=store).run("hi"))
    saved = run(store.load(result.run_id))
    assert (result.stop, saved.status, saved.stop, saved.text) == ("truncated", "finished", "truncated", "half")


def test_the_configuration_reaches_the_agent_built_from_it():
    model = FakeModel([cut_response("one "), text_response("two")])
    config = config_from_dict({"model": "fake/x", "on_max_tokens": "continue", "max_continuations": 1})
    result = run(build_agent(config, providers=[model]).run("go"))
    assert (result.stop, result.text) == ("completed", "one two")


def test_the_configuration_reaches_the_agent_opened_from_it():
    model = FakeModel([cut_response("half")])
    config = config_from_dict({"model": "fake/x"})

    async def go():
        async with open_agent(config, providers=[model]) as agent:
            return await agent.run("go")

    assert run(go()).stop == "truncated"


# --- the command line -----------------------------------------------------------------------------------------------
class _CutResult:
    """What the command line reads from a run whose answer was cut."""

    stop = "truncated"
    text = "half an answer"
    usage = Usage()
    events: list = []
    steps = 1
    error = None
    pending = ()


class _CutAgent:
    async def run(self, task):
        return _CutResult()

    async def resume(self, run_id, decisions=None):
        return _CutResult()


def test_run_exits_4_and_says_the_answer_was_cut(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "build_agent", lambda *a, **k: _CutAgent())
    assert main(["run", "hi", "--model", "echo/x"]) == 4
    out = capsys.readouterr()
    assert "half an answer" in out.out and "cut at max_tokens" in out.err


def test_resume_exits_4_and_says_the_answer_was_cut(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "c.toml"
    config.write_text('model = "echo/x"\n[durable]\ndir = "runs"\n', encoding="utf-8")
    monkeypatch.setattr(cli, "build_agent", lambda *a, **k: _CutAgent())
    assert main(["resume", "r1", "--config", str(config)]) == 4
    assert "cut at max_tokens" in capsys.readouterr().err

# --- the acceptance tests of docs/specs/max-tokens.md ------------------------------------------------------------------
# The tests above were written by the implementer (DeepSeek, attempt 4 of docs/experiments/deepseek-max-tokens.md). The tests
# below are the hidden acceptance tests it was graded with (tests/experiments/truncation_acceptance.py), kept here so the
# behaviour stays pinned.
import asyncio  # noqa: E402

import pytest  # noqa: E402

from aisdk.contract import Message, ModelResponse, TextPart, ToolCallPart, Usage  # noqa: E402
from aisdk.core.agent import Agent  # noqa: E402
from aisdk.core.tools import function_tool  # noqa: E402
from aisdk.testkit import FakeModel, text_response, tool_call_response  # noqa: E402


def cut(text, *calls, output_tokens=5):
    parts = [TextPart(text=text)] if text else []
    parts += [ToolCallPart(id=f"c{i}", name=name, arguments=args) for i, (name, args) in enumerate(calls, 1)]
    return ModelResponse(model="", content=tuple(parts), stop_reason="max_tokens", usage=Usage(input_tokens=10, output_tokens=output_tokens))


def agent(script, tools=(), **kw):
    model = FakeModel(script)
    return Agent(model="fake/x", providers=[model], tools=list(tools), **kw), model


def events_of(result, kind):
    return [e for e in result.events if e.type == kind]


class Spy:
    def __init__(self):
        self.calls = []

        @function_tool
        def act(x: int) -> str:
            """Act."""
            self.calls.append(x)
            return "done"

        self.tool = act


# --- the contract ---------------------------------------------------------------------------------------------------
def test_the_new_event_the_new_stop_and_the_two_settings_exist_with_their_defaults():
    from aisdk.contract.config import AgentConfig
    from aisdk.contract.events import AnswerTruncated, RunResult

    event = AnswerTruncated(step=2, output_tokens=7, continuing=True)
    assert event.type == "answer_truncated" and (event.step, event.output_tokens, event.continuing) == (2, 7, True)
    config = AgentConfig(model="a/b")
    assert config.on_max_tokens == "stop" and config.max_continuations == 2
    result = RunResult(run_id="r", stop="truncated", text="x", usage=Usage(), steps=1, messages=(), events=())
    assert RunResult.model_validate_json(result.model_dump_json()).stop == "truncated"


def test_the_settings_are_checked():
    from pydantic import ValidationError

    from aisdk.contract.config import AgentConfig

    for bad in ({"on_max_tokens": "sometimes"}, {"max_continuations": -1}, {"max_continuations": 11}):
        with pytest.raises(ValidationError):
            AgentConfig(model="a/b", **bad)


def test_the_new_event_is_part_of_the_event_union_and_exported():
    from pydantic import TypeAdapter

    import aisdk.contract as contract
    from aisdk.contract.events import AnswerTruncated, Event

    adapter = TypeAdapter(Event)
    event = AnswerTruncated(step=1, output_tokens=3, continuing=False)
    assert adapter.validate_json(adapter.dump_json(event)) == event
    assert contract.AnswerTruncated is AnswerTruncated


def test_the_continue_prompt_is_the_exact_text_of_the_spec():
    from aisdk.core.loop import CONTINUE_PROMPT

    assert CONTINUE_PROMPT == "Continue exactly where you stopped. Do not repeat anything you already wrote."


# --- rule 1: stop -----------------------------------------------------------------------------------------------------
def test_a_cut_answer_ends_the_run_as_truncated_by_default_with_the_event_right_before_run_finished():
    a, model = agent([cut("partial ans", output_tokens=9)])
    result = a.run_sync("go")
    assert result.stop == "truncated" and result.text == "partial ans" and result.error is None
    kinds = [e.type for e in result.events]
    assert kinds[-2:] == ["answer_truncated", "run_finished"]
    truncated = result.events[-2]
    assert (truncated.step, truncated.output_tokens, truncated.continuing) == (1, 9, False)
    assert result.events[-1].stop == "completed", "RunFinished keeps its pinned schema"
    assert model.calls == 1


def test_an_answer_that_is_not_cut_behaves_exactly_as_before():
    a, _ = agent([text_response("whole")])
    result = a.run_sync("go")
    assert result.stop == "completed" and result.text == "whole" and not events_of(result, "answer_truncated")


# --- rule 2: continue -------------------------------------------------------------------------------------------------
def test_continue_asks_the_model_to_go_on_and_joins_the_pieces_with_nothing_in_between():
    from aisdk.core.loop import CONTINUE_PROMPT

    a, model = agent([cut("Hel"), cut("lo, "), text_response("world")], on_max_tokens="continue", max_continuations=2)
    result = a.run_sync("say hello")
    assert result.stop == "completed" and result.text == "Hello, world" and model.calls == 3
    second = model.requests[1].messages
    assert second[-2].role == "assistant" and second[-2].text == "Hel"
    assert second[-1].role == "user" and second[-1].text == CONTINUE_PROMPT
    third = model.requests[2].messages
    assert [m.text for m in third[-4:]] == ["Hel", CONTINUE_PROMPT, "lo, ", CONTINUE_PROMPT]
    assert [e.continuing for e in events_of(result, "answer_truncated")] == [True, True]


def test_continuations_are_steps_and_their_usage_counts():
    a, _ = agent([cut("a"), text_response("b", usage=Usage(input_tokens=10, output_tokens=5))], on_max_tokens="continue")
    result = a.run_sync("go")
    assert result.steps == 2 and result.usage.input_tokens == 20 and result.usage.output_tokens == 10


def test_when_the_continuations_run_out_the_run_ends_truncated_with_every_piece_joined():
    a, model = agent([cut("a"), cut("b")], on_max_tokens="continue", max_continuations=1)
    result = a.run_sync("go")
    assert result.stop == "truncated" and result.text == "ab" and model.calls == 2
    assert [e.continuing for e in events_of(result, "answer_truncated")] == [True, False]
    assert [e.type for e in result.events][-2:] == ["answer_truncated", "run_finished"]


def test_zero_continuations_is_the_same_as_stop():
    a, model = agent([cut("x")], on_max_tokens="continue", max_continuations=0)
    result = a.run_sync("go")
    assert result.stop == "truncated" and model.calls == 1
    assert [e.continuing for e in events_of(result, "answer_truncated")] == [False]


def test_the_count_starts_again_after_an_answer_that_is_not_cut():
    spy = Spy()
    script = [cut("a"), tool_call_response(("act", {"x": 1})), cut("b"), text_response("c")]
    a, model = agent(script, tools=[spy.tool], on_max_tokens="continue", max_continuations=1)
    result = a.run_sync("go")
    assert result.stop == "completed" and spy.calls == [1] and model.calls == 4
    assert result.text == "bc", "the text is the last chain: the cut piece and the final answer"


def test_a_budget_hit_before_a_continuation_ends_the_run_with_stop_budget():
    from aisdk.contract.config import Budget

    a, model = agent([cut("a"), text_response("b")], on_max_tokens="continue", budget=Budget(max_steps=1))
    result = a.run_sync("go")
    assert result.stop == "budget" and model.calls == 1


# --- rule 3: a cut tool call is never run -----------------------------------------------------------------------------
def test_a_tool_call_in_a_cut_answer_is_not_run_and_is_removed_from_the_conversation():
    spy = Spy()
    a, model = agent([cut("calling", ("act", {"x": 1}))], tools=[spy.tool])
    result = a.run_sync("go")
    assert spy.calls == [] and result.stop == "truncated" and model.calls == 1
    kept = [m for m in result.messages if m.role == "assistant"]
    assert kept and not kept[-1].tool_calls and kept[-1].text == "calling"
    assert not events_of(result, "tool_requested")


def test_with_continue_a_cut_tool_call_is_dropped_and_the_model_is_asked_to_go_on():
    from aisdk.core.loop import CONTINUE_PROMPT

    spy = Spy()
    a, model = agent([cut("", ("act", {"x": 1})), tool_call_response(("act", {"x": 2})), text_response("ok")],
                     tools=[spy.tool], on_max_tokens="continue")
    result = a.run_sync("go")
    assert spy.calls == [2] and result.stop == "completed"
    second = model.requests[1].messages
    assert second[-2].role == "assistant" and not second[-2].tool_calls and second[-1].text == CONTINUE_PROMPT


# --- configuration, durable runs, the command line --------------------------------------------------------------------
def test_build_agent_passes_both_settings_from_the_configuration():
    from aisdk.config_loader import build_agent, config_from_dict

    model = FakeModel([cut("a"), text_response("b")])
    a = build_agent(config_from_dict({"model": "fake/x", "on_max_tokens": "continue", "max_continuations": 3}), providers=[model])
    result = asyncio.run(a.run("go"))
    assert result.stop == "completed" and result.text == "ab"


def test_a_durable_run_that_is_cut_ends_with_a_finished_checkpoint_saying_truncated():
    from aisdk.core.runstore import InMemoryRunStore

    store = InMemoryRunStore()
    a, _ = agent([cut("partial")], run_store=store)
    result = a.run_sync("go")
    saved = asyncio.run(store.load(result.run_id))
    assert saved.status == "finished" and saved.stop == "truncated"


def test_the_command_line_exits_with_4_and_says_the_answer_was_cut(tmp_path, monkeypatch, capsys):
    from aisdk.cli import main as cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "build_agent", lambda config, **kw: Agent(model="fake/x", providers=[FakeModel([cut("half")])]))
    assert cli.main(["run", "hi", "--model", "echo/demo"]) == 4
    assert "cut at max_tokens" in capsys.readouterr().err
