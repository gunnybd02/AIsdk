"""Acceptance tests for docs/specs/max-tokens.md. The file name does not start with test_, so the normal suite does not collect it; the
experiment runs it by name against a copy of the repository the implementer never saw it in.

Every test imports what it needs inside itself, so a partial implementation gets partial credit instead of one import error for all.
"""
import asyncio

import pytest

from aisdk.contract import Message, ModelResponse, TextPart, ToolCallPart, Usage
from aisdk.core.agent import Agent
from aisdk.core.tools import function_tool
from aisdk.testkit import FakeModel, text_response, tool_call_response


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
