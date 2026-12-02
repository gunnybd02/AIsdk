"""The agent as a whole: the one stream of events, tracers, streaming, errors, and the public surface."""
import asyncio

import pytest

import aisdk
from aisdk.contract import Message, Usage
from aisdk.contract.errors import ConfigError, ServerError
from aisdk.core import Agent, function_tool
from aisdk.testkit import FakeClock, FakeModel, text_response, tool_call_response


@function_tool
def ping() -> str:
    """Ping."""
    return "pong"


def one_tool_run(**kwargs):
    model = FakeModel([tool_call_response(("ping", {}), usage=Usage(input_tokens=10, output_tokens=2)),
                       text_response("done", usage=Usage(input_tokens=20, output_tokens=3))])
    agent = Agent(model="fake/x", providers=[model], tools=[ping], **kwargs)
    return agent, model


# --- one stream of events ------------------------------------------------------------------------------------------
def test_every_step_of_a_run_is_an_event_numbered_in_order_in_one_stream():
    clock = FakeClock()
    agent, _ = one_tool_run(clock=clock)
    result = agent.run_sync("go")
    events = result.events
    assert [e.type for e in events] == [
        "run_started", "model_requested", "model_responded", "tool_requested", "tool_returned",
        "model_requested", "model_responded", "run_finished",
    ]
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    assert {e.run_id for e in events} == {result.run_id} and result.run_id
    stamps = [e.ts for e in events]
    assert stamps == sorted(stamps) and stamps[0] > 0
    assert events[0].task == "go"
    assert (events[2].step, events[2].stop_reason) == (1, "tool_use")
    assert events[-1].stop == "completed" and events[-1].text == "done"


def test_the_stream_given_while_running_is_the_same_as_the_record_in_the_result():
    async def main():
        agent, _ = one_tool_run()
        return [event async for event in agent.stream("go")]

    streamed = asyncio.run(main())
    assert [e.type for e in streamed][0] == "run_started" and streamed[-1].type == "run_finished"
    assert [e.seq for e in streamed] == list(range(1, len(streamed) + 1))


def test_a_tracer_reads_the_same_events_and_a_broken_tracer_does_not_stop_the_run():
    class Recorder:
        def __init__(self):
            self.events = []

        def on_event(self, event):
            self.events.append(event)

    class Broken:
        def on_event(self, event):
            raise RuntimeError("tracer is down")

    recorder = Recorder()
    agent, _ = one_tool_run(tracers=[Broken(), recorder])
    result = agent.run_sync("go")
    assert recorder.events == list(result.events)
    assert result.stop == "completed"


def test_the_result_holds_the_whole_conversation_the_steps_and_the_summed_usage():
    agent, _ = one_tool_run()
    result = agent.run_sync("go")
    assert [m.role for m in result.messages] == ["user", "assistant", "user", "assistant"]
    assert result.steps == 2
    assert (result.usage.input_tokens, result.usage.output_tokens) == (30, 5)
    assert result.usage.cost_usd is None, "no price is known, so the cost is unknown and not zero"
    assert result.error is None


def test_a_conversation_can_be_carried_on_with_the_messages_of_the_last_result():
    model = FakeModel([text_response("first"), text_response("second")])
    agent = Agent(model="fake/x", providers=[model])
    first = agent.run_sync("one")
    second = agent.run_sync(first.messages + (Message.user("two"),))
    assert second.text == "second"
    assert [m.text for m in model.requests[1].messages] == ["one", "first", "two"]


# --- streaming -----------------------------------------------------------------------------------------------------
def test_with_streaming_on_text_and_tool_calls_come_out_before_the_answer_is_complete():
    model = FakeModel([tool_call_response(("ping", {}), text="thinking"), text_response("done")])
    result = Agent(model="fake/x", providers=[model], tools=[ping], stream=True).run_sync("go")
    kinds = [e.type for e in result.events]
    first = kinds.index("model_responded")
    assert "text_delta" in kinds[:first] and "tool_call_delta" in kinds[:first]
    delta = next(e for e in result.events if e.type == "tool_call_delta")
    assert (delta.name, delta.call_id, delta.index) == ("ping", "call_1", 0)
    assert next(e for e in result.events if e.type == "text_delta").text == "thinking"
    assert all(request.stream for request in model.requests)
    assert result.text == "done"


def test_without_streaming_there_are_no_deltas():
    agent, model = one_tool_run()
    result = agent.run_sync("go")
    assert not any(e.type in ("text_delta", "tool_call_delta") for e in result.events)
    assert not any(request.stream for request in model.requests)


# --- failures ------------------------------------------------------------------------------------------------------
def test_a_model_that_fails_ends_the_run_with_an_error_result_and_does_not_raise():
    model = FakeModel([ServerError("provider is down", status=503)])
    result = Agent(model="fake/x", providers=[model]).run_sync("go")
    assert result.stop == "error" and "ServerError: provider is down" in result.error
    assert result.events[-1].type == "run_finished" and result.events[-1].stop == "error"


def test_an_agent_with_a_setup_that_cannot_work_is_refused_at_once():
    model = FakeModel([])
    with pytest.raises(ConfigError, match="no provider serves"):
        Agent(model="other/x", providers=[model])
    with pytest.raises(ConfigError, match="two providers"):
        Agent(model="fake/x", providers=[model, FakeModel([])])
    with pytest.raises(ConfigError, match="two tools are named ping"):
        Agent(model="fake/x", providers=[model], tools=[ping, ping])
    with pytest.raises(ConfigError, match="task is empty"):
        Agent(model="fake/x", providers=[model]).run_sync([])


def test_a_model_string_names_its_provider_so_two_providers_can_live_side_by_side():
    a, b = FakeModel([text_response("from a")], provider_id="a"), FakeModel([text_response("from b")], provider_id="b")
    assert Agent(model="b/m", providers=[a, b]).run_sync("hi").text == "from b"
    assert a.calls == 0 and b.calls == 1


# --- the public surface --------------------------------------------------------------------------------------------
def test_the_package_exposes_a_small_public_surface_on_demand():
    assert aisdk.Agent is Agent
    assert aisdk.function_tool is function_tool
    assert aisdk.Budget and aisdk.Usage and aisdk.Message and aisdk.RunResult and aisdk.AgentConfig
    assert aisdk.CancelToken
    assert "Agent" in aisdk.__all__ and aisdk.__version__
    with pytest.raises(AttributeError):
        aisdk.no_such_name
