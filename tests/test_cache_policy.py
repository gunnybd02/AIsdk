"""The cache policy: where each provider's prompt is marked, and that the start of a conversation never changes."""
import json
import tempfile
from pathlib import Path

import pytest

from aisdk.contract import CacheConfig, Message, ModelRequest, TextPart, ToolCallPart, ToolResultPart, ToolSpec
from aisdk.contract.errors import ConfigError
from aisdk.core import Agent, function_tool
from aisdk.core.cache import (
    CacheMiddleware, apply_cache_policy, load_rules, rules_from_dict, strip_breakpoints,
)
from aisdk.testkit import FakeModel, text_response

RULES = load_rules()
AUTO = CacheConfig()


def conversation(turns: int, *, tools: int = 2, system: int = 2, model: str = "anthropic/claude-x") -> ModelRequest:
    """A user message, then ``turns`` rounds of assistant tool call and user tool result."""
    messages = [Message.user("first question")]
    for i in range(turns):
        messages.append(Message(role="assistant", content=(TextPart(text=f"thinking {i}"),
                                                           ToolCallPart(id=f"c{i}", name="t", arguments={"i": i}))))
        messages.append(Message(role="user", content=(ToolResultPart(call_id=f"c{i}", content=f"result {i}"),)))
    return ModelRequest(
        model=model, messages=tuple(messages),
        system=tuple(TextPart(text=f"system {i}") for i in range(system)),
        tools=tuple(ToolSpec(name=f"tool{i}") for i in range(tools)),
        cache_key="session-1",
    )


def marks(request: ModelRequest) -> list[str]:
    """Where the marks are, as readable places."""
    found = [f"tool:{t.name}" for t in request.tools if t.cache_breakpoint]
    found += [f"system:{i}" for i, p in enumerate(request.system) if p.cache_breakpoint]
    for i, message in enumerate(request.messages):
        found += [f"message:{i}.{j}" for j, p in enumerate(message.content) if getattr(p, "cache_breakpoint", False)]
    return found


def test_an_anthropic_style_request_gets_four_marks_the_tail_the_last_tool_the_last_system_part_and_the_earlier_turn():
    request = apply_cache_policy(conversation(3), RULES, AUTO)
    assert sorted(marks(request)) == sorted(["tool:tool1", "system:1", "message:6.0", "message:4.0"])
    assert request.cache_ttl == "5m"


def test_the_marks_are_the_last_part_of_the_last_message_even_when_that_message_has_several_parts():
    base = conversation(1, tools=0, system=0)
    last = Message(role="user", content=(ToolResultPart(call_id="c0", content="a"), TextPart(text="and more")))
    request = apply_cache_policy(base.model_copy(update={"messages": base.messages[:-1] + (last,)}), RULES, AUTO)
    assert "message:2.1" in marks(request) and "message:2.0" not in marks(request)


@pytest.mark.parametrize("turns", range(0, 25))
@pytest.mark.parametrize("tools,system", [(0, 0), (1, 0), (0, 1), (3, 3)])
def test_the_number_of_marks_never_goes_over_the_limit_of_the_provider(turns, tools, system):
    request = apply_cache_policy(conversation(turns, tools=tools, system=system), RULES, AUTO)
    assert 1 <= len(marks(request)) <= 4


def test_a_request_with_only_one_message_gets_only_the_tail_mark():
    request = apply_cache_policy(conversation(0, tools=0, system=0), RULES, AUTO)
    assert marks(request) == ["message:0.0"]


def test_with_fewer_marks_allowed_the_most_useful_places_win():
    rules = rules_from_dict({"providers": {"anthropic": {"kind": "breakpoints", "max_breakpoints": 2}}})
    request = apply_cache_policy(conversation(3), rules, AUTO)
    assert sorted(marks(request)) == sorted(["message:6.0", "tool:tool1"])
    assert request.cache_ttl is None, "this rule lists no lifetimes"


def test_the_lifetime_asked_for_is_used_when_the_provider_allows_it_and_the_first_allowed_one_otherwise():
    assert apply_cache_policy(conversation(1), RULES, CacheConfig(ttl="1h")).cache_ttl == "1h"
    rules = rules_from_dict({"providers": {"anthropic": {"kind": "breakpoints", "max_breakpoints": 4, "ttls": ["5m"]}}})
    assert apply_cache_policy(conversation(1), rules, CacheConfig(ttl="1h")).cache_ttl == "5m"


def test_the_policy_replaces_marks_that_were_already_there_and_gives_the_same_result_when_applied_again():
    once = apply_cache_policy(conversation(3), RULES, AUTO)
    assert apply_cache_policy(once, RULES, AUTO) == once
    odd = once.model_copy(update={"system": (once.system[0].model_copy(update={"cache_breakpoint": True}),) + once.system[1:]})
    assert apply_cache_policy(odd, RULES, AUTO) == once


def test_an_empty_text_part_is_never_marked():
    request = conversation(0, tools=0, system=0)
    request = request.model_copy(update={"messages": (Message(role="user", content=(TextPart(text="hi"), TextPart(text=""))),)})
    assert marks(apply_cache_policy(request, RULES, AUTO)) == ["message:0.0"]


def test_a_provider_that_is_not_in_the_rules_gets_its_request_back_untouched():
    request = conversation(3, model="mystery/model")
    assert apply_cache_policy(request, RULES, AUTO) is request
    assert marks(request) == [] and request.cache_key == "session-1"


def test_a_provider_that_routes_by_a_key_keeps_the_key_and_gets_no_marks():
    marked = apply_cache_policy(conversation(2, model="anthropic/x"), RULES, AUTO)
    request = marked.model_copy(update={"model": "openai/gpt-x"})
    out = apply_cache_policy(request, RULES, AUTO)
    assert marks(out) == [] and out.cache_key == "session-1" and out.cache_ttl is None


@pytest.mark.parametrize("model", ["deepseek/deepseek-chat", "gemini/gemini-x"])
def test_a_provider_that_caches_by_itself_gets_no_marks_but_keeps_its_key_for_routing(model):
    # Since slice 8 the key stays: an adapter may send it (prompt_cache_key) so later calls land on the host that holds the cache.
    out = apply_cache_policy(conversation(2, model=model), RULES, AUTO)
    assert marks(out) == [] and out.cache_key == "session-1" and out.cache_ttl is None


def test_cache_mode_none_takes_everything_off():
    marked = apply_cache_policy(conversation(2), RULES, AUTO)
    off = apply_cache_policy(marked, RULES, CacheConfig(mode="none"))
    assert marks(off) == [] and off.cache_key is None and off.cache_ttl is None


def test_the_policy_only_adds_marks_and_never_changes_content():
    for model in ("anthropic/x", "openai/x", "deepseek/x", "gemini/x"):
        request = conversation(4, model=model)
        assert strip_breakpoints(apply_cache_policy(request, RULES, AUTO)).messages == request.messages
        assert strip_breakpoints(apply_cache_policy(request, RULES, AUTO)).tools == request.tools
        assert strip_breakpoints(apply_cache_policy(request, RULES, AUTO)).system == request.system


def test_as_a_conversation_grows_what_was_sent_before_stays_byte_for_byte_the_same():
    previous = None
    for turns in range(0, 15):
        stripped = strip_breakpoints(apply_cache_policy(conversation(turns), RULES, AUTO))
        sent = [m.model_dump_json() for m in stripped.messages]
        if previous is not None:
            assert sent[: len(previous)] == previous, f"the start changed at turn {turns}"
        previous = sent


def test_the_marks_move_forward_with_the_conversation_so_the_last_call_ends_on_a_mark_of_the_next():
    before_tail = [m for m in marks(apply_cache_policy(conversation(3), RULES, AUTO)) if m.startswith("message")]
    after = [m for m in marks(apply_cache_policy(conversation(4), RULES, AUTO)) if m.startswith("message")]
    assert "message:6.0" in before_tail
    assert "message:6.0" in after, "the tail of the previous call is the earlier-turn mark of this one"


# --- the rules as data ---------------------------------------------------------------------------------------------
def test_the_rules_that_ship_with_the_sdk_say_how_the_known_providers_cache():
    assert RULES.providers["anthropic"].kind == "breakpoints" and RULES.providers["anthropic"].max_breakpoints == 4
    assert RULES.providers["openai"].kind == "key"
    assert RULES.providers["deepseek"].kind == "implicit" and RULES.providers["gemini"].kind == "implicit"
    assert RULES.for_model("anthropic/claude-x") == RULES.providers["anthropic"], "the claude family has the same rule"
    assert RULES.for_model("nobody/x") is None and RULES.for_model("no-slash") is None


def test_rules_can_be_read_from_a_file_and_a_wrong_file_says_what_is_wrong():
    with tempfile.TemporaryDirectory() as folder:
        good = Path(folder, "rules.json")
        good.write_text(json.dumps({"providers": {"acme": {"kind": "key"}}}), encoding="utf-8")
        assert load_rules(good).providers["acme"].kind == "key"
        bad = Path(folder, "bad.json")
        bad.write_text("{not json", encoding="utf-8")
        with pytest.raises(ConfigError, match="not valid JSON"):
            load_rules(bad)
    with pytest.raises(ConfigError, match="'providers' must be an object"):
        rules_from_dict({})
    with pytest.raises(ConfigError, match="needs a 'kind'"):
        rules_from_dict({"providers": {"x": {"kind": "magic"}}})
    with pytest.raises(ConfigError, match="max_breakpoints"):
        rules_from_dict({"providers": {"x": {"kind": "breakpoints"}}})
    with pytest.raises(ConfigError, match="bad 'max_breakpoints'"):
        rules_from_dict({"providers": {"x": {"kind": "key", "max_breakpoints": -1}}})


# --- as middleware, in a run ---------------------------------------------------------------------------------------
def test_the_middleware_marks_the_request_the_provider_receives():
    @function_tool
    def ping() -> str:
        """Ping."""
        return "pong"

    model = FakeModel([text_response("ok")], provider_id="anthropic")
    Agent(model="anthropic/claude-x", providers=[model], tools=[ping], system="be brief",
          middleware=[CacheMiddleware(CacheConfig(ttl="1h"))]).run_sync("hello")
    seen = model.requests[0]
    assert sorted(marks(seen)) == sorted(["tool:ping", "system:0", "message:0.0"])
    assert seen.cache_ttl == "1h"


def test_the_middleware_leaves_an_unlisted_provider_alone_in_a_run():
    model = FakeModel([text_response("ok")], provider_id="mystery")
    Agent(model="mystery/x", providers=[model], middleware=[CacheMiddleware()]).run_sync("hello")
    assert marks(model.requests[0]) == []
