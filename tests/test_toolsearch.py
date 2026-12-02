"""Tool search: tools are shown on demand, and with the feature off nothing changes."""
import json

import pytest

from aisdk.contract import Message, ToolSearchConfig
from aisdk.contract.errors import ConfigError
from aisdk.core import Agent, function_tool
from aisdk.core.toolsearch import SEARCH_TOOL_NAME, ToolSearch
from aisdk.testkit import FakeModel, text_response, tool_call_response


def make_tools(runs):
    @function_tool
    def read_file(path: str) -> str:
        """Read a text file from disk."""
        runs.append(("read_file", path))
        return "contents"

    @function_tool
    def send_email(to: str, body: str) -> str:
        """Send an email to a person."""
        runs.append(("send_email", to))
        return "sent"

    @function_tool
    def weather_forecast(city: str) -> str:
        """Get the weather forecast for a city."""
        runs.append(("weather_forecast", city))
        return "sunny"

    @function_tool
    def calendar_add(title: str) -> str:
        """Add an event to the calendar."""
        return "added"

    return [read_file, send_email, weather_forecast, calendar_add]


def names(request):
    return [t.name for t in request.tools]


def test_first_call_shows_only_the_pinned_tools_and_tool_search_and_found_tools_come_from_the_next_call():
    runs = []
    model = FakeModel([
        tool_call_response((SEARCH_TOOL_NAME, {"query": "weather in a city"})),
        tool_call_response(("weather_forecast", {"city": "Hue"})),
        text_response("sunny in Hue"),
    ])
    agent = Agent(model="fake/x", providers=[model], tools=make_tools(runs),
                  tool_search=ToolSearchConfig(enabled=True, pinned=("read_file",)))
    result = agent.run_sync("how is the weather in Hue?")
    assert result.text == "sunny in Hue" and runs == [("weather_forecast", "Hue")]
    assert names(model.requests[0]) == ["tool_search", "read_file"]
    assert names(model.requests[1]) == ["tool_search", "read_file", "weather_forecast"]
    assert names(model.requests[2]) == ["tool_search", "read_file", "weather_forecast"]
    found = json.loads(model.requests[1].messages[2].content[0].content)
    assert [t["name"] for t in found["tools"]] == ["weather_forecast"]
    assert model.requests[1].tools[2].input_schema["required"] == ["city"], "the full schema comes with it"


def test_found_tools_are_added_at_the_end_in_the_order_found_so_what_was_sent_stays_a_prefix():
    model = FakeModel([
        tool_call_response((SEARCH_TOOL_NAME, {"query": "email"})),
        tool_call_response((SEARCH_TOOL_NAME, {"query": "calendar event"})),
        text_response("ok"),
    ])
    Agent(model="fake/x", providers=[model], tools=make_tools([]),
          tool_search=ToolSearchConfig(enabled=True)).run_sync("go")
    sent = [names(r) for r in model.requests]
    assert sent[0] == ["tool_search"]
    assert sent[1] == ["tool_search", "send_email"]
    assert sent[2] == ["tool_search", "send_email", "calendar_add"]
    for earlier, later in zip(sent, sent[1:]):
        assert later[:len(earlier)] == earlier


def test_the_shown_tools_are_a_function_of_the_messages_so_a_resumed_conversation_shows_the_same_tools():
    first_model = FakeModel([tool_call_response((SEARCH_TOOL_NAME, {"query": "email"})), text_response("found")])
    agent = Agent(model="fake/x", providers=[first_model], tools=make_tools([]),
                  tool_search=ToolSearchConfig(enabled=True))
    result = agent.run_sync("find me a way to write mail")
    second_model = FakeModel([text_response("continuing")])
    again = Agent(model="fake/x", providers=[second_model], tools=make_tools([]),
                  tool_search=ToolSearchConfig(enabled=True))
    again.run_sync([*result.messages, Message.user("go on")])
    assert names(second_model.requests[0]) == ["tool_search", "send_email"]


def test_a_search_with_no_match_says_so_and_lists_what_exists_and_nothing_is_added():
    model = FakeModel([tool_call_response((SEARCH_TOOL_NAME, {"query": "zzz qqq"})), text_response("none")])
    Agent(model="fake/x", providers=[model], tools=make_tools([]),
          tool_search=ToolSearchConfig(enabled=True)).run_sync("go")
    answer = json.loads(model.requests[1].messages[2].content[0].content)
    assert answer["tools"] == [] and "no tool matches" in answer["note"]
    assert answer["available"] == ["calendar_add", "read_file", "send_email", "weather_forecast"]
    assert names(model.requests[1]) == ["tool_search"]


def test_results_are_ranked_and_limited_by_max_results():
    search = ToolSearch(make_tools([]), max_results=2)
    found = json.loads(search.search("send an email to a person about the weather"))
    assert [t["name"] for t in found["tools"]] == ["send_email", "weather_forecast"]
    assert len(json.loads(ToolSearch(make_tools([]), max_results=1).search("file email calendar weather"))["tools"]) == 1


def test_a_bad_query_is_an_error_the_model_can_read():
    model = FakeModel([tool_call_response((SEARCH_TOOL_NAME, {"query": "  "})), text_response("ok")])
    Agent(model="fake/x", providers=[model], tools=make_tools([]), tool_search=ToolSearchConfig(enabled=True)).run_sync("go")
    part = model.requests[1].messages[2].content[0]
    assert part.is_error and "needs a query" in part.content
    assert names(model.requests[1]) == ["tool_search"]


def test_pinned_names_must_exist_and_the_search_name_is_reserved():
    with pytest.raises(ConfigError, match="tool_search.pinned names tools that do not exist: nope"):
        Agent(model="fake/x", providers=[FakeModel([])], tools=make_tools([]),
              tool_search=ToolSearchConfig(enabled=True, pinned=("nope",)))

    @function_tool
    def tool_search(query: str) -> str:
        """Mine."""
        return ""

    with pytest.raises(ConfigError, match="already named 'tool_search'"):
        Agent(model="fake/x", providers=[FakeModel([])], tools=[tool_search],
              tool_search=ToolSearchConfig(enabled=True))


def test_when_every_tool_is_pinned_there_is_nothing_to_hide_and_no_search_tool_is_added():
    tools = make_tools([])
    model = FakeModel([text_response("ok")])
    Agent(model="fake/x", providers=[model], tools=tools,
          tool_search=ToolSearchConfig(enabled=True, pinned=tuple(t.spec.name for t in tools))).run_sync("go")
    assert names(model.requests[0]) == [t.spec.name for t in tools]


def test_with_the_feature_off_the_request_is_exactly_what_slice_1_sent():
    script = [tool_call_response(("read_file", {"path": "a"})), text_response("done")]
    plain, off, disabled = FakeModel(list(script)), FakeModel(list(script)), FakeModel(list(script))
    Agent(model="fake/x", providers=[plain], tools=make_tools([])).run_sync("go")
    Agent(model="fake/x", providers=[off], tools=make_tools([]), tool_search=None).run_sync("go")
    Agent(model="fake/x", providers=[disabled], tools=make_tools([]), tool_search=ToolSearchConfig()).run_sync("go")
    for other in (off, disabled):
        assert [r.tools for r in other.requests] == [r.tools for r in plain.requests]
        assert [r.messages for r in other.requests] == [r.messages for r in plain.requests]
    assert names(plain.requests[0]) == ["read_file", "send_email", "weather_forecast", "calendar_add"]
