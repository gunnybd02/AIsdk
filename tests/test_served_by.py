"""An answer from another host than the one before is announced with ServedByChanged: that call most likely lost the prompt cache."""
import asyncio

from pydantic import TypeAdapter

from aisdk.contract import Event, ServedByChanged
from aisdk.core.agent import Agent
from aisdk.core.session import InMemorySessionStore
from aisdk.core.tools import function_tool
from aisdk.testkit import FakeModel, text_response, tool_call_response


@function_tool
def look() -> str:
    """Look."""
    return "seen"


def hosted(response, host):
    return response.model_copy(update={"extra": {"served_by": host}}) if host else response


def script(*hosts):
    steps = [hosted(tool_call_response(("look", {})), h) for h in hosts[:-1]]
    return steps + [hosted(text_response("done"), hosts[-1])]


def run_with(*hosts, **kw):
    model = FakeModel(script(*hosts))
    return Agent(model="fake/x", providers=[model], tools=[look], **kw).run_sync("go")


def changes(result):
    return [e for e in result.events if isinstance(e, ServedByChanged)]


def test_a_change_of_host_is_announced_once_with_the_step_and_both_hosts():
    result = run_with("Sail Research", "Sail Research", "DeepInfra")
    assert [(e.step, e.before, e.after) for e in changes(result)] == [(3, "Sail Research", "DeepInfra")]
    kinds = [e.type for e in result.events]
    at = kinds.index("served_by_changed")
    assert kinds[at - 1] == "model_responded", "it comes right after the answer that moved"


def test_every_move_is_announced_even_back_to_an_earlier_host():
    result = run_with("A", "B", "A")
    assert [(e.before, e.after) for e in changes(result)] == [("A", "B"), ("B", "A")]


def test_the_same_host_all_along_or_no_host_at_all_is_silent():
    assert changes(run_with("A", "A", "A")) == []
    assert changes(run_with(None, None)) == []


def test_an_answer_without_a_host_between_two_with_the_same_host_is_silent():
    assert changes(run_with("A", None, "A")) == []


def test_the_first_host_seen_is_not_a_change():
    assert changes(run_with(None, "A")) == []


def test_a_host_change_against_the_saved_conversation_of_a_session_is_announced_too():
    sessions = InMemorySessionStore()
    Agent(model="fake/x", providers=[FakeModel([hosted(text_response("hi"), "Sail Research")])], session_store=sessions).run_sync(
        "one", session="s")
    second = Agent(model="fake/x", providers=[FakeModel([hosted(text_response("again"), "DeepInfra")])],
                   session_store=sessions).run_sync("two", session="s")
    assert [(e.step, e.before, e.after) for e in changes(second)] == [(1, "Sail Research", "DeepInfra")]


def test_the_event_is_part_of_the_event_union_and_round_trips():
    adapter = TypeAdapter(Event)
    event = ServedByChanged(step=2, before="a", after="b")
    assert adapter.validate_json(adapter.dump_json(event)) == event and event.type == "served_by_changed"


def test_streaming_runs_announce_it_too():
    model = FakeModel(script("A", "B"))

    async def go():
        return [e async for e in Agent(model="fake/x", providers=[model], tools=[look], stream=True).stream("go")]

    events = asyncio.run(go())
    assert [(e.before, e.after) for e in events if isinstance(e, ServedByChanged)] == [("A", "B")]
