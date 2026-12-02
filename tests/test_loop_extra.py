"""The extra data of a model answer goes into the assistant message, and from there into sessions, checkpoints and the next request."""
import asyncio

from aisdk.contract import Message, ModelResponse, TextPart, ToolCallPart, Usage
from aisdk.contract.config import Budget
from aisdk.core.agent import Agent
from aisdk.core.loop import CallModel, ModelReturned, RunState, RunTools, Start, step
from aisdk.core.runstore import InMemoryRunStore
from aisdk.core.session import InMemorySessionStore
from aisdk.testkit import FakeClock, FakeModel, text_response, tool_call_response

DETAILS = [{"type": "reasoning.text", "text": "think ✓", "format": "unknown", "index": 0}]


def run(coro):
    return asyncio.run(coro)


def with_extra(response, **extra):
    return response.model_copy(update={"extra": extra})


def test_the_loop_copies_extra_into_the_assistant_message_unchanged():
    state, _ = step(RunState(), Start(task=(Message.user("hi"),), now=0.0), budget=Budget())
    answer = ModelResponse(model="x/y", content=(TextPart(text="3"),), extra={"reasoning_details": DETAILS, "served_by": "A"})
    done, effects = step(state, ModelReturned(response=answer, now=1.0), budget=Budget())
    assert done.messages[-1].extra == {"reasoning_details": DETAILS, "served_by": "A"} and effects[0].stop == "completed"
    assert done.messages[-1].extra is not answer.extra, "a copy, not the same dictionary"


def test_extra_is_kept_on_a_message_that_asks_for_tools_and_empty_when_the_answer_has_none():
    state, _ = step(RunState(), Start(task=(Message.user("hi"),), now=0.0), budget=Budget())
    calls = ModelResponse(model="x/y", content=(ToolCallPart(id="c1", name="t", arguments={}),), stop_reason="tool_use",
                          extra={"reasoning_details": DETAILS})
    after, effects = step(state, ModelReturned(response=calls, now=1.0), budget=Budget())
    assert isinstance(effects[0], RunTools) and after.messages[-1].extra == {"reasoning_details": DETAILS}
    plain, _ = step(state, ModelReturned(response=ModelResponse(model="x/y", content=(TextPart(text="a"),)), now=1.0), budget=Budget())
    assert plain.messages[-1].extra == {}


def test_the_model_sees_the_extra_of_its_earlier_answer_in_the_next_request():
    model = FakeModel([with_extra(tool_call_response(("t", {})), reasoning_details=DETAILS), text_response("done")])

    from aisdk.core.tools import function_tool

    @function_tool
    def t() -> str:
        """A tool."""
        return "ok"

    result = run(Agent(model="fake/x", providers=[model], tools=[t]).run("go"))
    second = model.requests[1].messages
    assert second[1].role == "assistant" and second[1].extra == {"reasoning_details": DETAILS}
    assert result.messages[1].extra == {"reasoning_details": DETAILS} and result.messages[-1].extra == {}


def test_extra_is_saved_with_the_session_and_comes_back_to_the_model_in_the_next_run():
    sessions = InMemorySessionStore()
    model = FakeModel([with_extra(text_response("3"), reasoning_details=DETAILS), text_response("sure")])
    agent = Agent(model="fake/x", providers=[model], session_store=sessions)
    run(agent.run("how many r?", session="s"))
    assert run(sessions.load("s")).messages[1].extra == {"reasoning_details": DETAILS}
    run(agent.run("are you sure?", session="s"))
    assert model.requests[1].messages[1].extra == {"reasoning_details": DETAILS}


def test_extra_is_saved_in_the_checkpoint_of_a_durable_run():
    store = InMemoryRunStore(FakeClock())
    model = FakeModel([with_extra(text_response("3"), reasoning_details=DETAILS)])
    result = run(Agent(model="fake/x", providers=[model], run_store=store).run("hi"))
    saved = run(store.load(result.run_id))
    assert saved.messages[1].extra == {"reasoning_details": DETAILS}
    assert saved.model_dump_json() == type(saved).model_validate_json(saved.model_dump_json()).model_dump_json()


def test_a_model_that_returns_no_extra_changes_nothing_about_the_messages():
    model = FakeModel([text_response("hi", usage=Usage(input_tokens=1, output_tokens=1))])
    result = run(Agent(model="fake/x", providers=[model]).run("hello"))
    assert [m.extra for m in result.messages] == [{}, {}]
