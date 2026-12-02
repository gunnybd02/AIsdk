"""The agent: the one object a developer holds. It puts a model, tools, a budget and hooks together and runs them."""
import asyncio
from typing import AsyncIterator, Optional, Sequence, Union

from aisdk.contract.config import Budget, ToolSearchConfig
from aisdk.contract.errors import ConfigError
from aisdk.contract.events import Event, RunResult
from aisdk.contract.messages import Message, TextPart
from aisdk.core.cancel import CancelToken
from aisdk.core.pipeline import Middleware
from aisdk.core.runner import ModelRouter, Runner
from aisdk.core.toolsearch import ToolSearch, selector_for
from aisdk.ports.clock import Clock, SystemClock
from aisdk.ports.model import ModelProvider
from aisdk.ports.tools import Tool
from aisdk.ports.tracer import Tracer

Task = Union[str, Sequence[Message]]


class Agent:
    """An agent: a loop of model calls and tool calls, with a budget, hooks and a stream of events.

    Args:
        model: ``provider/name``, for example ``anthropic/claude-sonnet-5-5``.
        providers: the providers that can answer. One of them serves ``model``.
        tools: what the model may call.
        system: the system prompt.
        budget: caps for a run; by default 25 model calls.
        middleware: hooks around every model call, outermost first (see ``aisdk.core.pipeline``).
        tool_middleware: hooks around every tool call, outermost first.
        tracers: readers of the event stream.
        clock: the clock; a test passes a fake one.
        stream: ask the provider for the answer in pieces, so text and tool calls appear in the event stream as they come.
        max_tokens: the most tokens one model answer may have.
        session_id: sent to providers that route their cache by a key; by default one key per run.
        tool_search: when enabled, show the model only the pinned tools and ``tool_search`` at first (see
            ``aisdk.core.toolsearch``). Off by default: every tool is shown on every call.
    """

    def __init__(self, *, model: str, providers: Sequence[ModelProvider], tools: Sequence[Tool] = (),
                 system: Optional[str] = None, budget: Optional[Budget] = None,
                 middleware: Sequence[Middleware] = (), tool_middleware: Sequence[Middleware] = (),
                 tracers: Sequence[Tracer] = (), clock: Optional[Clock] = None, stream: bool = False,
                 max_tokens: int = 4096, session_id: Optional[str] = None,
                 tool_search: Optional[ToolSearchConfig] = None) -> None:
        names = [tool.spec.name for tool in tools]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            raise ConfigError(f"two tools are named {', '.join(duplicates)}")
        selector: Optional[ToolSearch] = None
        if tool_search is not None and tool_search.enabled:
            selector = selector_for(tools, tool_search.pinned, tool_search.max_results)
            if selector is not None:
                tools = [*tools, selector.tool]
        router = ModelRouter(providers)
        if not router.has(model):
            raise ConfigError(f"no provider serves the model {model!r}")
        self.model = model
        self._runner = Runner(
            router=router, model=model, system=(TextPart(text=system),) if system else (), tools=tools,
            budget=budget or Budget(), clock=clock or SystemClock(), tracers=tracers, stream=stream,
            max_tokens=max_tokens, session_id=session_id, model_middleware=middleware,
            tool_middleware=tool_middleware, tool_selector=selector,
        )

    @staticmethod
    def _messages(task: Task) -> tuple[Message, ...]:
        messages = (Message.user(task),) if isinstance(task, str) else tuple(task)
        if not messages:
            raise ConfigError("the task is empty")
        return messages

    async def run(self, task: Task, *, cancel: Optional[CancelToken] = None) -> RunResult:
        """Run to the end. ``task`` is a string, or the messages of a conversation to carry on."""
        return await self._runner.run(self._messages(task), cancel)

    def stream(self, task: Task, *, cancel: Optional[CancelToken] = None) -> AsyncIterator[Event]:
        """Run, and give each event as it happens."""
        return self._runner.stream(self._messages(task), cancel)

    def run_sync(self, task: Task) -> RunResult:
        """``run`` for code that is not async. Not for use inside a running event loop."""
        return asyncio.run(self.run(task))
