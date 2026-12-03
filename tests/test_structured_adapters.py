"""What the adapters send for structured output: tool_choice in each provider's own shape, response_format as OpenAI's JSON
schema mode, nothing new when neither is set; and a whole structured run through each adapter with a fake transport."""
import asyncio
import json
from typing import Literal

import pytest
from pydantic import BaseModel

from aisdk.adapters.anthropic import AnthropicProvider, HttpResponse
from aisdk.adapters.openai_compat import OpenAICompatProvider
from aisdk.contract import Message, ModelRequest, ToolSpec
from aisdk.core import Agent

SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
TOOL = ToolSpec(name="final_result", description="the answer", input_schema=SCHEMA)


class Transport:
    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    async def post(self, url, headers, body, timeout):
        self.sent.append(json.loads(body))
        return HttpResponse(status=200, headers={}, body=json.dumps(self.answers.pop(0)).encode())

    async def open_stream(self, url, headers, body, timeout):  # pragma: no cover - not streamed here
        raise AssertionError("not streamed")


ANTHROPIC_ANSWER = {"id": "m", "model": "claude-x", "role": "assistant", "stop_reason": "tool_use",
                    "content": [{"type": "tool_use", "id": "t1", "name": "final_result", "input": {"n": 7}}],
                    "usage": {"input_tokens": 10, "output_tokens": 3}}
OPENAI_ANSWER = {"id": "g", "model": "deepseek/x", "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
    "role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {
        "name": "final_result", "arguments": "{\"n\": 7}"}}]}}], "usage": {"prompt_tokens": 10, "completion_tokens": 3}}
OPENAI_TEXT = {"id": "g", "model": "deepseek/x", "choices": [{"index": 0, "finish_reason": "stop", "message": {
    "role": "assistant", "content": "{\"n\": 8}"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 3}}


def anthropic(*answers):
    transport = Transport(*answers)
    return AnthropicProvider("test-key", transport=transport), transport


def openai(*answers):
    transport = Transport(*answers)
    return OpenAICompatProvider("openrouter", transport=transport, api_key="proxy-injected",
                                base_url="https://openrouter.ai/api/v1"), transport


def send(provider, transport, **kw):
    model = "anthropic/claude-x" if isinstance(provider, AnthropicProvider) else "openrouter/deepseek/x"
    asyncio.run(provider.complete(ModelRequest(model=model, messages=(Message.user("hi"),), **kw)))
    return transport.sent[-1]


@pytest.mark.parametrize("choice,shape", [("final_result", {"type": "tool", "name": "final_result"}), ("any", {"type": "any"}),
                                          ("auto", {"type": "auto"}), ("none", {"type": "none"})])
def test_anthropic_tool_choice(choice, shape):
    body = send(*anthropic(ANTHROPIC_ANSWER), tools=(TOOL,), tool_choice=choice)
    assert body["tool_choice"] == shape


@pytest.mark.parametrize("choice,shape", [("final_result", {"type": "function", "function": {"name": "final_result"}}),
                                          ("any", "required"), ("auto", "auto"), ("none", "none")])
def test_openai_tool_choice(choice, shape):
    body = send(*openai(OPENAI_ANSWER), tools=(TOOL,), tool_choice=choice)
    assert body["tool_choice"] == shape


def test_openai_response_format_is_the_json_schema_mode():
    body = send(*openai(OPENAI_TEXT), response_format={"name": "invoice", "schema": SCHEMA})
    assert body["response_format"] == {"type": "json_schema", "json_schema": {"name": "invoice", "schema": SCHEMA, "strict": False}}


def test_anthropic_leaves_response_format_out_and_neither_adapter_sends_tool_choice_without_tools():
    assert "response_format" not in send(*anthropic(ANTHROPIC_ANSWER), response_format={"name": "x", "schema": SCHEMA})
    assert "tool_choice" not in send(*anthropic(ANTHROPIC_ANSWER), tool_choice="auto")
    assert "tool_choice" not in send(*openai(OPENAI_TEXT), tool_choice="auto")


def test_without_the_new_fields_the_bodies_are_as_before():
    for body in (send(*anthropic(ANTHROPIC_ANSWER), tools=(TOOL,)), send(*openai(OPENAI_ANSWER), tools=(TOOL,))):
        assert "tool_choice" not in body and "response_format" not in body


class Number(BaseModel):
    n: int
    kind: Literal["count"] = "count"


@pytest.mark.parametrize("make,answer", [(anthropic, ANTHROPIC_ANSWER), (openai, OPENAI_ANSWER)])
def test_a_whole_structured_run_through_each_adapter(make, answer):
    provider, transport = make(answer)
    model = "anthropic/claude-x" if isinstance(provider, AnthropicProvider) else "openrouter/deepseek/x"
    result = Agent(model=model, providers=[provider]).run_sync("count", output=Number)
    assert result.output == {"n": 7, "kind": "count"} and result.output_as(Number) == Number(n=7)
    names = [t.get("name") or t["function"]["name"] for t in transport.sent[0]["tools"]]
    assert names == ["final_result"] and "tool_choice" not in transport.sent[0]


def test_native_mode_through_openrouter_reads_the_json_text():
    provider, transport = openai(OPENAI_TEXT)
    from aisdk.core.output import OutputSpec
    result = Agent(model="openrouter/deepseek/x", providers=[provider]).run_sync("count", output=OutputSpec.from_model(Number, mode="native"))
    assert result.output == {"n": 8, "kind": "count"}
    assert transport.sent[0]["response_format"]["json_schema"]["schema"] == Number.model_json_schema() and "tools" not in transport.sent[0]
