"""Fakes for tests: a scripted model and a clock that does not wait.

``FakeModel`` answers from a script, in order, and records every request it gets, so a test can say exactly what the
model saw. ``FakeClock`` moves time forward when something sleeps, so retries and budgets run instantly.
"""
import asyncio
import json
from typing import AsyncIterator, Mapping, Optional, Sequence, Union

from aisdk.contract.messages import TextPart, ToolCallPart
from aisdk.contract.model import ModelRequest, ModelResponse, StreamChunk
from aisdk.contract.usage import Usage

ScriptItem = Union[ModelResponse, BaseException]


def text_response(text: str, *, usage: Optional[Usage] = None, model: str = "") -> ModelResponse:
    """A scripted answer that ends the turn with some text."""
    return ModelResponse(model=model, content=(TextPart(text=text),), stop_reason="end_turn",
                         usage=usage or Usage(input_tokens=10, output_tokens=5))


def tool_call_response(*calls: tuple[str, dict], text: str = "", usage: Optional[Usage] = None,
                       model: str = "") -> ModelResponse:
    """A scripted answer that asks for tools. Each call is ``(name, arguments)``; ids are ``call_1``, ``call_2``..."""
    parts: list = [TextPart(text=text)] if text else []
    parts += [ToolCallPart(id=f"call_{i}", name=name, arguments=arguments) for i, (name, arguments) in enumerate(calls, 1)]
    return ModelResponse(model=model, content=tuple(parts), stop_reason="tool_use",
                         usage=usage or Usage(input_tokens=10, output_tokens=5))


class FakeModel:
    """A model that answers from a script.

    Args:
        script: answers in order. An exception in the script is raised at its turn instead of answering.
        provider_id: the provider part of the model strings it serves.
        fail_on: ``{call number: exception}``. Call numbers start at 1. A call that fails this way does not use up an
            item of the script, so the same script can be read again after a retry.
        delay_s: real seconds to wait before each answer, to test timeouts.
    """

    def __init__(self, script: Sequence[ScriptItem] = (), *, provider_id: str = "fake",
                 fail_on: Optional[Mapping[int, BaseException]] = None, delay_s: float = 0.0) -> None:
        self.provider_id = provider_id
        self.requests: list[ModelRequest] = []
        self._script = list(script)
        self._fail_on = dict(fail_on or {})
        self._delay_s = delay_s
        self._cursor = 0

    @property
    def calls(self) -> int:
        """How many calls were made, failed ones included."""
        return len(self.requests)

    async def _answer(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        if self._delay_s:
            await asyncio.sleep(self._delay_s)
        error = self._fail_on.get(len(self.requests))
        if error is not None:
            raise error
        if self._cursor >= len(self._script):
            raise AssertionError(f"FakeModel script is used up: call {len(self.requests)} has no answer")
        item = self._script[self._cursor]
        self._cursor += 1
        if isinstance(item, BaseException):
            raise item
        return item if item.model else item.model_copy(update={"model": request.model})

    async def complete(self, request: ModelRequest) -> ModelResponse:
        """The next answer of the script."""
        return await self._answer(request)

    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamChunk]:
        """The next answer of the script, as chunks: one per text part, one per tool call, then ``done``."""
        response = await self._answer(request)
        index = 0
        for part in response.content:
            if isinstance(part, TextPart) and part.text:
                yield StreamChunk(type="text_delta", text=part.text)
            elif isinstance(part, ToolCallPart):
                yield StreamChunk(type="tool_call_delta", index=index, call_id=part.id, name=part.name,
                                  arguments_delta=json.dumps(part.arguments))
                index += 1
        yield StreamChunk(type="done", response=response)


class FakeClock:
    """A clock that never waits: ``sleep`` moves time forward and records how long it was asked to wait."""

    def __init__(self, start: float = 1000.0) -> None:
        self._now = start
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self._now

    def wall_time(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        """Move time forward without sleeping."""
        self._now += seconds

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self._now += max(0.0, seconds)
        await asyncio.sleep(0)
