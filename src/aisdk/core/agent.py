"""The agent: the one object a developer holds. It puts a model, tools, a budget and hooks together and runs them."""
import asyncio
from contextvars import ContextVar
from typing import Any, AsyncIterator, Awaitable, Callable, Literal, Mapping, Optional, Sequence, Union

from aisdk.contract.config import Budget, ToolSearchConfig
from aisdk.contract.errors import ConfigError
from aisdk.contract.durable import RunCheckpoint
from aisdk.contract.events import Event, MemoryRecalled, RunResult, SessionLoaded
from aisdk.contract.messages import Message, TextPart
from aisdk.core.cancel import CancelToken
from aisdk.core.memory import recall
from aisdk.core.output import OutputSpec
from aisdk.core.pause import Decision, DeferringApprover
from aisdk.core.pipeline import Middleware
from aisdk.core.runner import Durable, ModelRouter, RunSetup, Runner
from aisdk.core.session import repair_messages
from aisdk.core.toolsearch import ToolSearch, selector_for
from aisdk.ports.clock import Clock, SystemClock
from aisdk.ports.memory import MemoryStore
from aisdk.ports.approval import ApprovalDecision, ApprovalRequest
from aisdk.ports.model import ModelProvider
from aisdk.ports.runstore import RunStore
from aisdk.ports.session import SessionStore, check_session_id
from aisdk.ports.tools import Tool
from aisdk.ports.tracer import Tracer

Task = Union[str, Sequence[Message]]

# The session of the run in progress, for tools that want to record it (the memory tools do). Set by ``Agent.run``/``stream``.
current_session: ContextVar[Optional[str]] = ContextVar("aisdk_current_session", default=None)


# The decisions given to ``Agent.resume``, for the approver of a durable run to read (see ``ResumeApprover``).
resume_decisions: ContextVar[Mapping[str, Decision]] = ContextVar("aisdk_resume_decisions", default={})


class ResumeApprover:
    """The approver of a durable run that has nobody to ask now: a call with a decision given at ``resume`` gets it, any other
    call pauses the run (see ``core.pause``)."""

    async def ask(self, request: ApprovalRequest) -> ApprovalDecision:
        return await DeferringApprover(resume_decisions.get()).ask(request)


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
        on_max_tokens: what to do when an answer is cut at ``max_tokens``: ``stop`` (the default) ends the run as
            ``truncated``, ``continue`` asks the model to go on from where it stopped.
        max_continuations: how many times in a row the model is asked to go on (with ``on_max_tokens="continue"``).
        session_id: sent to providers that route their cache by a key; by default one key per run.
        tool_search: when enabled, show the model only the pinned tools and ``tool_search`` at first (see
            ``aisdk.core.toolsearch``). Off by default: every tool is shown on every call.
        extra_system: more system text after ``system`` (rules files, the list of skills).
        session_store: where ``run(..., session=id)`` loads and saves conversations. Without one, ``session=`` is an error.
        run_store: makes runs durable: a checkpoint of each run is saved after every step and tool result, and ``resume`` can
            carry a run on. See ``aisdk.core.runner.Durable``.
        unfinished: what ``resume`` does with a tool call that had begun and left no result: ``fail`` (an error result, the call
            is not repeated) or ``rerun``.
        memory: a memory store; with ``recall`` > 0, the best notes for the task are put in the system text at the start of
            each run (once, so the text is the same for every model call of the run).
    """

    def __init__(self, *, model: str, providers: Sequence[ModelProvider], tools: Sequence[Tool] = (),
                 system: Optional[str] = None, budget: Optional[Budget] = None,
                 middleware: Sequence[Middleware] = (), tool_middleware: Sequence[Middleware] = (),
                 tracers: Sequence[Tracer] = (), clock: Optional[Clock] = None, stream: bool = False,
                 max_tokens: int = 4096, session_id: Optional[str] = None,
                 on_max_tokens: Literal["stop", "continue"] = "stop", max_continuations: int = 2,
                 tool_search: Optional[ToolSearchConfig] = None, extra_system: Sequence[TextPart] = (),
                 session_store: Optional[SessionStore] = None, memory: Optional[MemoryStore] = None,
                 recall: int = 0, run_store: Optional[RunStore] = None,
                 unfinished: Literal["fail", "rerun"] = "fail", output: Any = None) -> None:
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
        self._output = self._output_spec(output, names)
        self._names = names
        self._sessions = session_store
        self._memory = memory
        self._recall = recall
        self._run_store = run_store
        self._unfinished = unfinished
        self._runner = Runner(
            router=router, model=model, system=((TextPart(text=system),) if system else ()) + tuple(extra_system),
            tools=tools,
            budget=budget or Budget(), clock=clock or SystemClock(), tracers=tracers, stream=stream,
            max_tokens=max_tokens, session_id=session_id, model_middleware=middleware,
            tool_middleware=tool_middleware, tool_selector=selector, on_max_tokens=on_max_tokens,
            max_continuations=max_continuations,
        )

    @staticmethod
    def _output_spec(shape: Any, names: Sequence[str]) -> Optional[OutputSpec]:
        if shape is None:
            return None
        spec = OutputSpec.of(shape)
        if spec.mode == "tool" and spec.name in names:
            raise ConfigError(f"the output tool is named {spec.name!r}, like a tool of the agent: give the output another name")
        return spec

    def _pick_output(self, shape: Any) -> Optional[OutputSpec]:
        return self._output if shape is None else self._output_spec(shape, self._names)

    @staticmethod
    def _messages(task: Task) -> tuple[Message, ...]:
        messages = (Message.user(task),) if isinstance(task, str) else tuple(task)
        if not messages:
            raise ConfigError("the task is empty")
        return messages

    def _saver(self, session: str, version: Optional[int]) -> Callable[[tuple[Message, ...]], Awaitable[Mapping[str, object]]]:
        store = self._sessions

        async def save(final: tuple[Message, ...]) -> Mapping[str, object]:
            return {"session_id": session, "session_version": await store.save(session, final, version)}  # type: ignore[union-attr]

        return save

    async def _recalled(self, query: str, prelude: list[Event]) -> tuple[TextPart, ...]:
        if self._memory is None or self._recall <= 0 or not query:
            return ()
        block, ids = await recall(self._memory, query, self._recall)
        if block is None:
            return ()
        prelude.append(MemoryRecalled(ids=ids))
        return (block,)

    def _durable(self, session: Optional[str], checkpoint: Optional[RunCheckpoint] = None) -> Optional[Durable]:
        if self._run_store is None:
            return None
        return Durable(self._run_store, self._unfinished, checkpoint, session)

    async def _setup(self, task: Task, session: Optional[str], output: Any = None,
                     budget: Optional[Budget] = None) -> tuple[tuple[Message, ...], RunSetup]:
        """Load the session and recall notes: the messages to start from, and what the run adds to the agent's setup."""
        new = self._messages(task)
        messages = new
        prelude: list[Event] = []
        on_done = None
        if session is not None:
            if self._sessions is None:
                raise ConfigError("no session store: set [session] dir in the configuration, or give session_store")
            check_session_id(session)
            saved = await self._sessions.load(session)
            prior, repaired = repair_messages(saved.messages) if saved is not None else ((), 0)
            prelude.append(SessionLoaded(session_id=session, messages=len(prior), repaired=repaired))
            messages = prior + new
            on_done = self._saver(session, saved.version if saved is not None else None)
        extra = await self._recalled(_last_user_text(new), prelude)
        return messages, RunSetup(prelude=tuple(prelude), system_extra=extra, cache_key=session, on_done=on_done,
                                  durable=self._durable(session), output=self._pick_output(output), budget=budget)

    async def run(self, task: Task, *, cancel: Optional[CancelToken] = None, session: Optional[str] = None,
                  output: Any = None, budget: Optional[Budget] = None) -> RunResult:
        """Run to the end. ``task`` is a string, or the messages of a conversation to carry on.

        With ``output`` (a pydantic model, any type pydantic reads, a JSON Schema dict, or an ``OutputSpec``), the final answer
        must fit it: ``result.output`` holds it as data and ``result.output_as(Model)`` gives it typed. An answer that does not
        fit goes back to the model with what is wrong; if it never fits, ``result.stop`` is ``invalid_output``. Without it, the
        agent's own output setting is used, if it has one. ``budget`` replaces the agent's caps for this run only.

        With ``session``, the saved conversation of that id is loaded first (a turn cut short is repaired), the task is added
        to it, and the whole conversation is saved when the run ends, however it ends. Saving raises ``SessionConflict`` if
        someone else saved that session in the meantime.
        """
        messages, setup = await self._setup(task, session, output, budget)
        token = current_session.set(session)
        try:
            return await self._runner.run(messages, cancel, setup)
        finally:
            current_session.reset(token)

    async def stream(self, task: Task, *, cancel: Optional[CancelToken] = None, session: Optional[str] = None,
                     output: Any = None) -> AsyncIterator[Event]:
        """Run, and give each event as it happens. ``session`` and ``output`` work as in ``run``."""
        messages, setup = await self._setup(task, session, output)
        current_session.set(session)
        async for event in self._runner.stream(messages, cancel, setup):
            yield event

    def run_sync(self, task: Task, *, session: Optional[str] = None, output: Any = None) -> RunResult:
        """``run`` for code that is not async. Not for use inside a running event loop."""
        return asyncio.run(self.run(task, session=session, output=output))

    async def resume(self, run_id: str, *, decisions: Optional[Mapping[str, Decision]] = None,
                     cancel: Optional[CancelToken] = None, output: Any = None) -> RunResult:
        """Carry on a durable run from its last checkpoint, in this process or another.

        Tool calls that already have a result are not run again. A call that had begun and left no result is closed with an
        error, or run again, as ``unfinished`` says. ``decisions`` answers the calls a paused run waits for, by call id: ``True``
        approves, ``False`` refuses (the model reads the refusal), or give an ``ApprovalDecision``. A call with no decision
        pauses the run again. Resuming a run that finished, or that does not exist, is a ``ConfigError``; resuming one that
        another process resumed first is a ``RunConflict``. A run that must end with an ``output`` needs it again here, unless
        the agent has its own output setting.
        """
        if self._run_store is None:
            raise ConfigError("no run store: set [durable] dir in the configuration, or give run_store")
        checkpoint = await self._run_store.load(run_id)
        if checkpoint is None:
            raise ConfigError(f"there is no saved run {run_id!r}")
        if checkpoint.status == "finished":
            raise ConfigError(f"the run {run_id!r} already finished ({checkpoint.stop}): there is nothing to resume")
        unknown = sorted(set(decisions or {}) - {p.call.id for p in checkpoint.pending})
        if unknown:
            raise ConfigError(f"the run {run_id!r} is not waiting for {', '.join(unknown)}")
        prelude: list[Event] = []
        on_done = None
        if checkpoint.session_id is not None:
            if self._sessions is None:
                raise ConfigError(f"the run {run_id!r} belongs to session {checkpoint.session_id!r}: no session store")
            saved = await self._sessions.load(checkpoint.session_id)
            on_done = self._saver(checkpoint.session_id, saved.version if saved is not None else None)
        extra = await self._recalled(checkpoint.task, prelude)
        setup = RunSetup(prelude=tuple(prelude), system_extra=extra, cache_key=checkpoint.session_id, on_done=on_done,
                         durable=self._durable(checkpoint.session_id, checkpoint), output=self._pick_output(output))
        decided = resume_decisions.set(dict(decisions or {}))
        current = current_session.set(checkpoint.session_id)
        try:
            return await self._runner.run(checkpoint.messages, cancel, setup)
        finally:
            current_session.reset(current)
            resume_decisions.reset(decided)

    async def runs(self, status: Optional[str] = None) -> list[RunCheckpoint]:
        """The saved durable runs, newest first; only those with this status when ``status`` is given."""
        if self._run_store is None:
            raise ConfigError("no run store: set [durable] dir in the configuration, or give run_store")
        found = [c for c in [await self._run_store.load(i) for i in await self._run_store.list()] if c is not None]
        found = [c for c in found if status is None or c.status == status]
        return sorted(found, key=lambda c: (-c.updated_at, c.run_id))
