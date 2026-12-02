"""The agent: the one object a developer holds. It puts a model, tools, a budget and hooks together and runs them."""
import asyncio
from contextvars import ContextVar
from typing import AsyncIterator, Awaitable, Callable, Mapping, Optional, Sequence, Union

from aisdk.contract.config import Budget, ToolSearchConfig
from aisdk.contract.errors import ConfigError
from aisdk.contract.events import Event, MemoryRecalled, RunResult, SessionLoaded
from aisdk.contract.messages import Message, TextPart
from aisdk.core.cancel import CancelToken
from aisdk.core.memory import recall
from aisdk.core.pipeline import Middleware
from aisdk.core.runner import ModelRouter, RunSetup, Runner
from aisdk.core.session import repair_messages
from aisdk.core.toolsearch import ToolSearch, selector_for
from aisdk.ports.clock import Clock, SystemClock
from aisdk.ports.memory import MemoryStore
from aisdk.ports.model import ModelProvider
from aisdk.ports.session import SessionStore, check_session_id
from aisdk.ports.tools import Tool
from aisdk.ports.tracer import Tracer

Task = Union[str, Sequence[Message]]

# The session of the run in progress, for tools that want to record it (the memory tools do). Set by ``Agent.run``/``stream``.
current_session: ContextVar[Optional[str]] = ContextVar("aisdk_current_session", default=None)


def _last_user_text(messages: Sequence[Message]) -> str:
    for message in reversed(messages):
        if message.role == "user" and message.text:
            return message.text
    return ""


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
        extra_system: more system text after ``system`` (rules files, the list of skills).
        session_store: where ``run(..., session=id)`` loads and saves conversations. Without one, ``session=`` is an error.
        memory: a memory store; with ``recall`` > 0, the best notes for the task are put in the system text at the start of
            each run (once, so the text is the same for every model call of the run).
    """

    def __init__(self, *, model: str, providers: Sequence[ModelProvider], tools: Sequence[Tool] = (),
                 system: Optional[str] = None, budget: Optional[Budget] = None,
                 middleware: Sequence[Middleware] = (), tool_middleware: Sequence[Middleware] = (),
                 tracers: Sequence[Tracer] = (), clock: Optional[Clock] = None, stream: bool = False,
                 max_tokens: int = 4096, session_id: Optional[str] = None,
                 tool_search: Optional[ToolSearchConfig] = None, extra_system: Sequence[TextPart] = (),
                 session_store: Optional[SessionStore] = None, memory: Optional[MemoryStore] = None,
                 recall: int = 0) -> None:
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
        self._sessions = session_store
        self._memory = memory
        self._recall = recall
        self._runner = Runner(
            router=router, model=model, system=((TextPart(text=system),) if system else ()) + tuple(extra_system),
            tools=tools,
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

    async def _setup(self, task: Task, session: Optional[str]) -> tuple[tuple[Message, ...], RunSetup]:
        """Load the session and recall notes: the messages to start from, and what the run adds to the agent's setup."""
        messages = self._messages(task)
        prelude: list[Event] = []
        on_done: Optional[Callable[[tuple[Message, ...]], Awaitable[Mapping[str, object]]]] = None
        if session is not None:
            if self._sessions is None:
                raise ConfigError("no session store: set [session] dir in the configuration, or give session_store")
            check_session_id(session)
            store = self._sessions
            saved = await store.load(session)
            prior, repaired = repair_messages(saved.messages) if saved is not None else ((), 0)
            prelude.append(SessionLoaded(session_id=session, messages=len(prior), repaired=repaired))
            messages = prior + messages
            version = saved.version if saved is not None else None

            async def save(final: tuple[Message, ...]) -> Mapping[str, object]:
                return {"session_id": session, "session_version": await store.save(session, final, version)}

            on_done = save
        extra: tuple[TextPart, ...] = ()
        if self._memory is not None and self._recall > 0:
            query = _last_user_text(self._messages(task))
            block, ids = await recall(self._memory, query, self._recall) if query else (None, ())
            if block is not None:
                extra = (block,)
                prelude.append(MemoryRecalled(ids=ids))
        return messages, RunSetup(prelude=tuple(prelude), system_extra=extra, cache_key=session, on_done=on_done)

    async def run(self, task: Task, *, cancel: Optional[CancelToken] = None, session: Optional[str] = None) -> RunResult:
        """Run to the end. ``task`` is a string, or the messages of a conversation to carry on.

        With ``session``, the saved conversation of that id is loaded first (a turn cut short is repaired), the task is added
        to it, and the whole conversation is saved when the run ends, however it ends. Saving raises ``SessionConflict`` if
        someone else saved that session in the meantime.
        """
        messages, setup = await self._setup(task, session)
        token = current_session.set(session)
        try:
            return await self._runner.run(messages, cancel, setup)
        finally:
            current_session.reset(token)

    async def stream(self, task: Task, *, cancel: Optional[CancelToken] = None,
                     session: Optional[str] = None) -> AsyncIterator[Event]:
        """Run, and give each event as it happens. ``session`` works as in ``run``."""
        messages, setup = await self._setup(task, session)
        current_session.set(session)
        async for event in self._runner.stream(messages, cancel, setup):
            yield event

    def run_sync(self, task: Task, *, session: Optional[str] = None) -> RunResult:
        """``run`` for code that is not async. Not for use inside a running event loop."""
        return asyncio.run(self.run(task, session=session))
