"""The OpenAI-style adapter writes cache marks in the shape OpenRouter documents, sends the cache key where it is safe to, and sends
exactly the old body when nothing is marked."""
import asyncio
import json

import pytest

from aisdk.adapters import openai_compat
from aisdk.adapters.anthropic import HttpResponse
from aisdk.adapters.openai_compat import OpenAICompatProvider
from aisdk.config_loader import build_agent, config_from_dict
from aisdk.contract import Message, ModelRequest, TextPart, ToolCallPart, ToolResultPart, ToolSpec

ANSWER = {"id": "g", "provider": "Anthropic", "choices": [{"index": 0, "finish_reason": "stop",
                                                            "message": {"role": "assistant", "content": "ok"}}],
          "usage": {"prompt_tokens": 10, "completion_tokens": 1}}


class Net:
    def __init__(self):
        self.bodies = []

    async def post(self, url, headers, body, timeout):
        self.bodies.append(json.loads(body))
        return HttpResponse(status=200, headers={}, body=json.dumps(ANSWER).encode())


def run(coro):
    return asyncio.run(coro)


def send(request, provider_id="openrouter", **kw):
    net = Net()
    run(OpenAICompatProvider(provider_id, api_key="k", transport=net, **kw).complete(request))
    return net.bodies[0]


def marked(text):
    return TextPart(text=text, cache_breakpoint=True)


EPHEMERAL = {"type": "ephemeral"}


def test_nothing_marked_and_no_key_means_the_old_body_to_the_byte():
    body = send(ModelRequest(model="openrouter/x/y", messages=(Message.user("hi"),), system=(TextPart(text="a"), TextPart(text="b"))))
    assert body["messages"] == [{"role": "system", "content": "ab"}, {"role": "user", "content": "hi"}]
    assert "prompt_cache_key" not in body and "cache_control" not in json.dumps(body)


def test_a_marked_system_part_turns_the_system_into_parts_and_only_the_marked_one_carries_the_mark():
    body = send(ModelRequest(model="openrouter/anthropic/claude-x", messages=(Message.user("hi"),),
                             system=(TextPart(text="rules"), marked("big reference"))))
    assert body["messages"][0] == {"role": "system", "content": [
        {"type": "text", "text": "rules"}, {"type": "text", "text": "big reference", "cache_control": EPHEMERAL}]}
    assert body["messages"][1] == {"role": "user", "content": "hi"}, "an unmarked message stays a plain string"


def test_a_marked_user_message_and_the_one_hour_lifetime():
    body = send(ModelRequest(model="openrouter/anthropic/claude-x", messages=(Message(role="user", content=(marked("q"),)),),
                             cache_ttl="1h"))
    assert body["messages"][0]["content"] == [{"type": "text", "text": "q", "cache_control": {"type": "ephemeral", "ttl": "1h"}}]


def test_a_marked_tool_result_carries_the_mark_and_an_unmarked_one_stays_a_string():
    call = Message(role="assistant", content=(ToolCallPart(id="c1", name="t", arguments={}), ToolCallPart(id="c2", name="t", arguments={})))
    results = Message(role="user", content=(ToolResultPart(call_id="c1", content="one"),
                                            ToolResultPart(call_id="c2", content="two", cache_breakpoint=True)))
    body = send(ModelRequest(model="openrouter/anthropic/claude-x", messages=(Message.user("go"), call, results)))
    tools = [m for m in body["messages"] if m["role"] == "tool"]
    assert tools[0]["content"] == "one"
    assert tools[1]["content"] == [{"type": "text", "text": "two", "cache_control": EPHEMERAL}]


def test_a_mark_on_a_tool_definition_is_not_sent_because_the_documented_places_are_message_parts():
    body = send(ModelRequest(model="openrouter/anthropic/claude-x", messages=(Message.user("hi"),),
                             tools=(ToolSpec(name="t", cache_breakpoint=True),)))
    assert "cache_control" not in json.dumps(body["tools"])


@pytest.mark.parametrize("provider_id, options, sent", [("openrouter", {}, True), ("openai", {}, True), ("localai", {}, False),
                                                         ("localai", {"prompt_cache_key": True}, True),
                                                         ("openrouter", {"prompt_cache_key": False}, False)])
def test_the_cache_key_is_sent_to_openai_and_openrouter_by_default_and_the_option_decides_elsewhere(provider_id, options, sent):
    body = send(ModelRequest(model=f"{provider_id}/m", messages=(Message.user("hi"),), cache_key="run-1"), provider_id, options=options)
    assert (body.get("prompt_cache_key") == "run-1") is sent and ("prompt_cache_key" in body) is sent


@pytest.fixture
def net(monkeypatch):
    sent = Net()
    monkeypatch.setattr(openai_compat, "UrllibTransport", lambda: sent)
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    return sent


def test_through_the_whole_agent_claude_on_openrouter_gets_marks_and_a_key(net):
    config = config_from_dict({"model": "openrouter/anthropic/claude-haiku-x", "system": "You are helpful."})
    result = run(build_agent(config).run("hello"))
    body = net.bodies[0]
    assert body["messages"][0]["content"] == [{"type": "text", "text": "You are helpful.", "cache_control": EPHEMERAL}]
    assert body["messages"][-1]["content"] == [{"type": "text", "text": "hello", "cache_control": EPHEMERAL}]
    assert body["prompt_cache_key"] == result.run_id


def test_through_the_whole_agent_deepseek_on_openrouter_gets_no_marks_but_the_key(net):
    result = run(build_agent(config_from_dict({"model": "openrouter/deepseek/deepseek-x", "system": "s"})).run("hello"))
    body = net.bodies[0]
    assert "cache_control" not in json.dumps(body) and body["prompt_cache_key"] == result.run_id
    assert body["messages"] == [{"role": "system", "content": "s"}, {"role": "user", "content": "hello"}]


def test_cache_mode_none_sends_neither_marks_nor_key(net):
    config = config_from_dict({"model": "openrouter/anthropic/claude-x", "system": "s", "cache": {"mode": "none"}})
    run(build_agent(config).run("hello"))
    assert "cache_control" not in json.dumps(net.bodies[0]) and "prompt_cache_key" not in net.bodies[0]
