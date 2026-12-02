"""The shared check of the model port: every ``ModelProvider`` must pass it, the fake and the real ones alike.

The caller builds the provider so that it answers three calls in order, the way its own tests fake the network:
the text request, the tool request, then the text request again (for the stream).
"""
from typing import Any

from aisdk.contract.model import ModelRequest, ModelResponse
from aisdk.ports.model import ModelProvider


async def check_model_provider(provider: ModelProvider, text_request: ModelRequest, tool_request: ModelRequest, *,
                               expected_text: str, expected_tool: str, expected_args: dict[str, Any]) -> None:
    """Raise ``AssertionError`` if the provider breaks the contract of the model port.

    Args:
        provider: the provider under test.
        text_request: a request whose answer is ``expected_text`` and nothing else.
        tool_request: a request whose answer is one call of ``expected_tool`` with ``expected_args``.
        expected_text: the answer to the text request.
        expected_tool: the tool the answer to the tool request asks for.
        expected_args: the arguments of that call.
    """
    assert isinstance(provider, ModelProvider), "the provider does not fit the ModelProvider port"
    assert provider.provider_id and "/" not in provider.provider_id, "provider_id is a plain name"

    answer = await provider.complete(text_request)
    assert isinstance(answer, ModelResponse), "complete() returns a ModelResponse"
    assert answer.text == expected_text, f"text answer is {answer.text!r}"
    assert answer.tool_calls == (), "a text answer has no tool call"
    assert answer.stop_reason == "end_turn", f"stop reason is {answer.stop_reason!r}"
    assert answer.model, "the response names the model that answered"
    assert answer.usage.input_tokens >= answer.usage.cache_read_tokens >= 0, "cache reads are part of the input"

    called = await provider.complete(tool_request)
    assert called.stop_reason == "tool_use", f"stop reason is {called.stop_reason!r}"
    assert len(called.tool_calls) == 1, "one tool call"
    call = called.tool_calls[0]
    assert (call.name, call.arguments) == (expected_tool, expected_args), f"tool call is {call.name} {call.arguments}"
    assert call.id, "a tool call has an id"

    chunks = [chunk async for chunk in provider.stream(text_request)]
    assert chunks, "stream() yields chunks"
    assert chunks[-1].type == "done" and chunks[-1].response is not None, "the last chunk is done, with the response"
    assert all(chunk.type != "done" for chunk in chunks[:-1]), "nothing follows the done chunk"
    streamed = "".join(chunk.text or "" for chunk in chunks if chunk.type == "text_delta")
    assert streamed == expected_text, f"streamed text is {streamed!r}"
    assert chunks[-1].response.text == expected_text, "the done chunk holds the whole answer"
