"""The runner: does what the loop asks for, and writes everything that happens to one stream of events.

The loop (``loop.step``) decides; the runner calls the model, runs the tools, watches for a cancel, stamps each event
with its number, and hands each event to the tracers. While a model call or the tools run, events made inside them (a
middleware that retries, a streamed piece of text, a tool that finishes) are collected and come out in order.
"""
import asyncio
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Mapping, Optional, Sequence

from aisdk.contract.config import Budget
from aisdk.contract.errors import ConfigError, ServerError, ToolError
from aisdk.contract.events import (
    BudgetExceeded, Event, ModelRequested, ModelResponded, RunFinished, RunResult, RunStarted, TextDelta,
    ToolCallDelta, ToolRequested, ToolReturned,
)
from aisdk.contract.messages import Message, TextPart, ToolCallPart, ToolResultPart
from aisdk.contract.model import ModelRequest, ModelResponse, ToolSpec, split_model
from aisdk.core.cancel import CancelToken
from aisdk.core.loop import (
    CallModel, Cancelled, Failed, Finish, ModelReturned, RunState, RunTools, Start, ToolsReturned, step,
)
from aisdk.core.pipeline import Middleware, compose, emit, event_sink
from aisdk.ports.clock import Clock
from aisdk.ports.model import ModelProvider
from aisdk.ports.tools import Closable, Tool, ToolSelector
from aisdk.ports.tracer import Tracer


class ModelRouter:
    """The end of the model pipeline: sends a request to the provider named in its model string."""

    def __init__(self, providers: Sequence[ModelProvider]) -> None:
        self._providers: dict[str, ModelProvider] = {}
        for provider in providers:
            if provider.provider_id in self._providers:
                raise ConfigError(f"two providers are named {provider.provider_id!r}")
            self._providers[provider.provider_id] = provider

    def has(self, model: str) -> bool:
        """Whether a provider serves this model string."""
        return split_model(model)[0] in self._providers

    async def route(self, request: ModelRequest) -> ModelResponse:
        """Answer a request. A streamed request puts its pieces in the event stream as it goes."""
        provider = self._providers.get(split_model(request.model)[0])
        if provider is None:
            raise ConfigError(f"no provider serves the model {request.model!r}")
        if not request.stream:
            return await provider.complete(request)
        final: Optional[ModelResponse] = None
        async for chunk in provider.stream(request):
            if chunk.type == "text_delta":
                emit(TextDelta(text=chunk.text or ""))
            elif chunk.type == "tool_call_delta":
                emit(ToolCallDelta(index=chunk.index or 0, call_id=chunk.call_id, name=chunk.name,
                                   arguments_delta=chunk.arguments_delta or ""))
            elif chunk.type == "done":
                final = chunk.response
        if final is None:
            raise ServerError("the stream ended without a final answer")
        return final


@dataclass
class _Outcome:
    """How a model call or a batch of tools ended: a value, an error, or a cancel."""

    value: Any = None
    error: Optional[BaseException] = None
    cancelled: bool = False


@dataclass
class _Holder:
    """Gives the caller of ``_execute`` the last state of the run, and what ``on_done`` returned."""

    state: RunState = field(default_factory=RunState)
    extras: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RunSetup:
    """What one run adds to the agent's own setup.

    ``prelude`` events come out right after ``RunStarted``. ``system_extra`` is system text put after the agent's own (notes
    recalled for this run). ``cache_key`` replaces the default one (the run id). ``on_done`` is awaited when the run has ended,
    before its last events, with the final messages; the ``session_id`` and ``session_version`` it returns go to the result.
    """

    prelude: tuple[Event, ...] = ()
    system_extra: tuple[TextPart, ...] = ()
    cache_key: Optional[str] = None
    on_done: Optional[Callable[[tuple[Message, ...]], Awaitable[Mapping[str, Any]]]] = None


def _describe(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


def _last_user_text(task: Sequence[Message]) -> str:
    for message in reversed(task):
        if message.role == "user" and message.text:
            return message.text
    return ""


class Runner:
    """Runs one agent. It holds the setup; every call to ``run`` or ``stream`` is a new run with its own state."""

    def __init__(self, *, router: ModelRouter, model: str, system: tuple[TextPart, ...], tools: Sequence[Tool],
                 budget: Budget, clock: Clock, tracers: Sequence[Tracer], stream: bool, max_tokens: int,
                 session_id: Optional[str], model_middleware: Sequence[Middleware],
                 tool_middleware: Sequence[Middleware], tool_selector: Optional[ToolSelector] = None) -> None:
        self._model = model
        self._system = system
        self._tools: Mapping[str, Tool] = {tool.spec.name: tool for tool in tools}
        self._tool_specs: tuple[ToolSpec, ...] = tuple(tool.spec for tool in tools)
        self._tool_selector = tool_selector
        self._budget = budget
        self._clock = clock
        self._tracers = tuple(tracers)
        self._stream = stream
        self._max_tokens = max_tokens
        self._session_id = session_id
        self._model_call: Callable[[Any], Awaitable[Any]] = compose(model_middleware, router.route)
        self._tool_call: Callable[[Any], Awaitable[Any]] = compose(tool_middleware, self._run_tool)

    # --- the public calls ------------------------------------------------------------------------------------------
    async def stream(self, task: Sequence[Message], cancel: Optional[CancelToken] = None,
                     setup: Optional[RunSetup] = None) -> AsyncIterator[Event]:
        """Run, and give each event as it happens."""
        async for event in self._execute(tuple(task), cancel or CancelToken(), _Holder(), setup or RunSetup()):
            yield event

    async def run(self, task: Sequence[Message], cancel: Optional[CancelToken] = None,
                  setup: Optional[RunSetup] = None) -> RunResult:
        """Run to the end and give the result."""
        holder = _Holder()
        events: list[Event] = []
        async for event in self._execute(tuple(task), cancel or CancelToken(), holder, setup or RunSetup()):
            events.append(event)
        finished = events[-1]
        assert isinstance(finished, RunFinished)
        return RunResult(run_id=finished.run_id, stop=finished.stop, text=finished.text, usage=finished.usage,
                         steps=holder.state.steps, messages=holder.state.messages, events=tuple(events),
                         error=finished.error, session_id=holder.extras.get("session_id"),
                         session_version=holder.extras.get("session_version"))

    # --- the run ---------------------------------------------------------------------------------------------------
    async def _execute(self, task: tuple[Message, ...], cancel: CancelToken, holder: _Holder,
                       setup: RunSetup) -> AsyncIterator[Event]:
        run_id = uuid.uuid4().hex[:12]
        seq = 0

        def publish(event: Event) -> Event:
            nonlocal seq
            seq += 1
            stamped = event.model_copy(update={"seq": seq, "ts": self._clock.wall_time(), "run_id": run_id})
            for tracer in self._tracers:
                try:
                    tracer.on_event(stamped)
                except Exception:  # a broken tracer must not stop the run
                    pass
            return stamped

        yield publish(RunStarted(task=_last_user_text(task)))
        for event in setup.prelude:
            yield publish(event)
        state, effects = step(RunState(), Start(task=task, now=self._clock.now()), budget=self._budget)
        while True:
            holder.state = state
            effect = effects[0]
            if isinstance(effect, Finish):
                if setup.on_done is not None:  # saved whatever way the run ended: done, failed, cancelled or over budget
                    holder.extras = dict(await setup.on_done(state.messages))
                if effect.hit is not None:
                    yield publish(BudgetExceeded(kind=effect.hit.kind, limit=effect.hit.limit, used=effect.hit.used))
                yield publish(RunFinished(stop=effect.stop, text=effect.text, usage=state.usage, error=effect.error))
                return
            if cancel.is_cancelled:
                state, effects = step(state, Cancelled(), budget=self._budget)
                continue

            if isinstance(effect, CallModel):
                yield publish(ModelRequested(step=effect.step, model=self._model))
                shown = (self._tool_selector.visible(state.messages) if self._tool_selector is not None
                         else self._tool_specs)
                request = ModelRequest(model=self._model, messages=state.messages, system=self._system + setup.system_extra,
                                       tools=shown, max_tokens=self._max_tokens, stream=self._stream,
                                       cache_key=setup.cache_key or self._session_id or run_id)
                outcome = _Outcome()
                async for event in self._drive(self._model_call(request), cancel, outcome):
                    yield publish(event)
                if outcome.cancelled:
                    inp: Any = Cancelled()
                elif outcome.error is not None:
                    inp = Failed(error=_describe(outcome.error))
                else:
                    response: ModelResponse = outcome.value
                    yield publish(ModelResponded(step=effect.step, model=response.model,
                                                 stop_reason=response.stop_reason, usage=response.usage))
                    inp = ModelReturned(response=response, now=self._clock.now())
            elif isinstance(effect, RunTools):
                for call in effect.calls:
                    yield publish(ToolRequested(call_id=call.id, name=call.name, arguments=call.arguments))
                used = {call.name for call in effect.calls if call.name in self._tools}
                cleanups = [tool.cleanup for name in sorted(used)
                            if isinstance(tool := self._tools[name], Closable)]
                outcome = _Outcome()
                async for event in self._drive(self._run_calls(effect.calls), cancel, outcome, cleanups):
                    yield publish(event)
                if outcome.cancelled:
                    inp = Cancelled()
                elif outcome.error is not None:
                    inp = Failed(error=_describe(outcome.error))
                else:
                    inp = ToolsReturned(results=outcome.value, now=self._clock.now())
            else:  # pragma: no cover - the loop only returns the three effects above
                raise TypeError(f"unknown effect {effect!r}")
            state, effects = step(state, inp, budget=self._budget)

    # --- tools -----------------------------------------------------------------------------------------------------
    async def _run_calls(self, calls: tuple[ToolCallPart, ...]) -> tuple[ToolResultPart, ...]:
        """Run every call at once. The results come back in the order of the calls, whatever order they finish in."""
        return tuple(await asyncio.gather(*(self._one_call(call) for call in calls)))

    async def _one_call(self, call: ToolCallPart) -> ToolResultPart:
        started = self._clock.now()
        try:
            result = await self._tool_call(call)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # a middleware that fails must not take the other tools down
            result = ToolResultPart(call_id=call.id, content=_describe(e), is_error=True)
        emit(ToolReturned(call_id=call.id, name=call.name, is_error=result.is_error,
                          duration_s=max(0.0, self._clock.now() - started)))
        return result

    async def _run_tool(self, call: ToolCallPart) -> ToolResultPart:
        """The end of the tool pipeline. A failure becomes a result with ``is_error``, so the model can read it."""
        tool = self._tools.get(call.name)
        if tool is None:
            return ToolResultPart(call_id=call.id, content=f"unknown tool: {call.name}", is_error=True)
        try:
            return ToolResultPart(call_id=call.id, content=await tool.call(dict(call.arguments)))
        except asyncio.CancelledError:
            raise
        except ToolError as e:
            return ToolResultPart(call_id=call.id, content=str(e), is_error=True)
        except Exception as e:
            return ToolResultPart(call_id=call.id, content=f"{call.name} failed: {_describe(e)}", is_error=True)

    # --- waiting for a call while its events come out, and watching for a cancel ------------------------------------
    async def _drive(self, work: Awaitable[Any], cancel: CancelToken, outcome: _Outcome,
                     cleanups: Sequence[Callable[[], Awaitable[None]]] = ()) -> AsyncIterator[Event]:
        pending: list[Event] = []
        wake = asyncio.Event()

        def sink(event: Event) -> None:
            pending.append(event)
            wake.set()

        token = event_sink.set(sink)
        try:
            task = asyncio.ensure_future(work)  # the task copies the context now, sink included
        finally:
            event_sink.reset(token)
        cancel_wait = asyncio.ensure_future(cancel.wait())
        try:
            while True:
                wake.clear()
                while pending:
                    yield pending.pop(0)
                if task.done():
                    break
                waiter = asyncio.ensure_future(wake.wait())
                try:
                    await asyncio.wait({task, cancel_wait, waiter}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    waiter.cancel()
                if not task.done() and cancel_wait.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    for cleanup in cleanups:
                        try:
                            await cleanup()
                        except Exception:  # cleaning up must not hide the cancel
                            pass
                    outcome.cancelled = True
                    break
            while pending:
                yield pending.pop(0)
            if not outcome.cancelled:
                if task.cancelled():
                    outcome.cancelled = True
                elif task.exception() is not None:
                    outcome.error = task.exception()
                else:
                    outcome.value = task.result()
        finally:
            cancel_wait.cancel()
            if not task.done():
                task.cancel()
