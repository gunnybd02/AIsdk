"""The runner: does what the loop asks for, and writes everything that happens to one stream of events.

The loop (``loop.step``) decides; the runner calls the model, runs the tools, watches for a cancel, stamps each event
with its number, and hands each event to the tracers. While a model call or the tools run, events made inside them (a
middleware that retries, a streamed piece of text, a tool that finishes) are collected and come out in order.
"""
import asyncio
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Literal, Mapping, Optional, Sequence

from aisdk.contract.config import Budget
from aisdk.contract.durable import PendingApproval, RunCheckpoint
from aisdk.contract.errors import ConfigError, ServerError, ToolError
from aisdk.contract.events import (
    AnswerTruncated, BudgetExceeded, Event, ServedByChanged, ModelRequested, ModelResponded, OutputAccepted, OutputRejected,
    RunFinished, RunPaused, RunResult, RunResumed, RunStarted, SubagentFinished, TextDelta, ToolCallDelta, ToolRequested,
    ToolReturned,
)
from aisdk.contract.messages import Message, TextPart, ToolCallPart, ToolResultPart
from aisdk.contract.model import ModelRequest, ModelResponse, ToolSpec, split_model
from aisdk.contract.usage import Usage
from aisdk.core.budget import check_budget
from aisdk.core.cancel import CancelToken
from aisdk.core.delegation import CALL_ID, PURSE, Purse
from aisdk.core.loop import (
    CallModel, Cancelled, Failed, Finish, ModelReturned, RunState, RunTools, Start, ToolsReturned, _last_assistant_text,
    step,
)
from aisdk.core.output import OutputSpec
from aisdk.core.pause import PauseRequested
from aisdk.core.pipeline import Middleware, compose, emit, event_sink
from aisdk.core.resume import plan_resume
from aisdk.ports.clock import Clock
from aisdk.ports.model import ModelProvider
from aisdk.ports.runstore import RunStore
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
    """Gives the caller of ``_execute`` the last state of the run, and what ``on_done`` returned. ``stop`` is the stop of
    the result when it is not the one of ``RunFinished``: a run whose answer was cut at ``max_tokens`` ends as
    ``truncated``, though the event still says ``completed``."""

    state: RunState = field(default_factory=RunState)
    extras: dict = field(default_factory=dict)
    stop: Optional[str] = None
    output: Any = None


@dataclass(frozen=True)
class Durable:
    """Makes a run durable: a checkpoint goes to ``store`` after every step and every tool result. ``checkpoint`` is set when
    the run is resumed from one. ``unfinished`` is what to do with a tool call that began and left no result."""

    store: RunStore
    unfinished: Literal["fail", "rerun"] = "fail"
    checkpoint: Optional[RunCheckpoint] = None
    session_id: Optional[str] = None


class _Journal:
    """The checkpoint of one run as it is written: the state of the loop, and the tool calls of the batch in progress."""

    def __init__(self, durable: Durable, run_id: str, clock: Clock, task: str) -> None:
        self._store = durable.store
        self._run_id = run_id
        self._clock = clock
        self._task = task
        self._session_id = durable.session_id
        self.version: Optional[int] = durable.checkpoint.version if durable.checkpoint is not None else None
        self.snapshot = RunState()
        self.done: dict[str, ToolResultPart] = {}
        self.started: list[str] = []
        self.pending: list[tuple[ToolCallPart, str]] = []
        self._lock = asyncio.Lock()

    def clear(self) -> None:
        self.done, self.started, self.pending = {}, [], []

    async def save(self, status: str = "running", *, stop: Optional[str] = None, text: str = "",
                   error: Optional[str] = None) -> None:
        async with self._lock:
            state = self.snapshot
            checkpoint = RunCheckpoint(
                run_id=self._run_id, version=1, status=status, messages=state.messages,  # type: ignore[arg-type]
                usage=state.usage, steps=state.steps, elapsed_s=max(0.0, self._clock.now() - state.started_at),
                done_results=dict(self.done), started=tuple(self.started),
                pending=tuple(PendingApproval(call=c, reason=r) for c, r in self.pending), task=self._task,
                session_id=self._session_id, stop=stop, text=text, error=error)
            self.version = (await self._store.save(checkpoint, self.version)).version

    async def begin(self, call: ToolCallPart) -> None:
        self.started.append(call.id)
        await self.save()

    async def returned(self, call: ToolCallPart, result: ToolResultPart) -> None:
        self.started = [i for i in self.started if i != call.id]
        self.done[call.id] = result
        await self.save()

    def paused(self, call: ToolCallPart, reason: str) -> None:
        self.started = [i for i in self.started if i != call.id]
        self.pending.append((call, reason))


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
    durable: Optional[Durable] = None
    output: Optional[OutputSpec] = None
    budget: Optional[Budget] = None  # this run's caps instead of the agent's (a child agent's call gets its own)


def _describe(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


def _last_user_text(task: Sequence[Message]) -> str:
    for message in reversed(task):
        if message.role == "user" and message.text:
            return message.text
    return ""


def _ask_for_output(request: ModelRequest, output: OutputSpec, tool_choice: Optional[str]) -> ModelRequest:
    """The request of a run that must end with data fitting ``output``: the output tool, or the schema in the system text and,
    in ``native`` mode, the provider's own JSON schema mode too."""
    if output.mode == "tool":
        return request.model_copy(update={"tools": request.tools + (output.tool(),), "tool_choice": tool_choice,
                                          "system": request.system + (TextPart(text=output.tool_hint()),)})
    update: dict[str, Any] = {"system": request.system + (TextPart(text=output.instructions()),)}
    if output.mode == "native":
        update["response_format"] = output.response_format()
    return request.model_copy(update=update)


class Runner:
    """Runs one agent. It holds the setup; every call to ``run`` or ``stream`` is a new run with its own state."""

    def __init__(self, *, router: ModelRouter, model: str, system: tuple[TextPart, ...], tools: Sequence[Tool],
                 budget: Budget, clock: Clock, tracers: Sequence[Tracer], stream: bool, max_tokens: int,
                 session_id: Optional[str], model_middleware: Sequence[Middleware],
                 tool_middleware: Sequence[Middleware], tool_selector: Optional[ToolSelector] = None,
                 on_max_tokens: Literal["stop", "continue"] = "stop", max_continuations: int = 2) -> None:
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
        self._on_max_tokens = on_max_tokens
        self._max_continuations = max_continuations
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
        if isinstance(finished, RunPaused):
            return RunResult(run_id=finished.run_id, stop="paused", text="", usage=holder.state.usage,
                             steps=holder.state.steps, messages=holder.state.messages, events=tuple(events),
                             pending=holder.extras.get("pending", ()))
        assert isinstance(finished, RunFinished)
        return RunResult(run_id=finished.run_id, stop=holder.stop or finished.stop, text=finished.text,
                         usage=finished.usage, steps=holder.state.steps, messages=holder.state.messages,
                         events=tuple(events), error=finished.error, session_id=holder.extras.get("session_id"),
                         session_version=holder.extras.get("session_version"), output=holder.output)

    # --- the run ---------------------------------------------------------------------------------------------------
    async def _execute(self, task: tuple[Message, ...], cancel: CancelToken, holder: _Holder,
                       setup: RunSetup) -> AsyncIterator[Event]:
        durable = setup.durable
        budget = setup.budget or self._budget
        resuming = durable.checkpoint if durable is not None else None
        run_id = resuming.run_id if resuming is not None else uuid.uuid4().hex[:12]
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

        journal = _Journal(durable, run_id, self._clock, _last_user_text(task)) if durable is not None else None
        if resuming is not None:
            plan = plan_resume(resuming.messages, resuming.done_results, resuming.started,
                               durable.unfinished)  # type: ignore[union-attr]
            state = RunState(messages=resuming.messages, usage=resuming.usage, steps=resuming.steps,
                             started_at=self._clock.now() - resuming.elapsed_s)
            yield publish(RunResumed(from_step=resuming.steps, skipped=plan.skipped, rerun=plan.rerun,
                                     failed=plan.failed))
            for event in setup.prelude:
                yield publish(event)
            if plan.kind == "tools":
                effects: list = [RunTools(calls=plan.to_run)]
                journal.done = dict(plan.known)  # type: ignore[union-attr]
            elif plan.kind == "finished":
                effects = [Finish(stop="completed", text=_last_assistant_text(state.messages))]
            else:
                hit = check_budget(budget, steps=state.steps, usage=state.usage,
                                   elapsed=self._clock.now() - state.started_at)
                effects = ([Finish(stop="budget", hit=hit, text=_last_assistant_text(state.messages))] if hit is not None
                           else [CallModel(step=state.steps + 1)])
        else:
            yield publish(RunStarted(task=_last_user_text(task)))
            for event in setup.prelude:
                yield publish(event)
            state, effects = step(RunState(), Start(task=task, now=self._clock.now()), budget=budget)
        if journal is not None and not isinstance(effects[0], Finish):
            journal.snapshot = state
            await journal.save()
        cut: Optional[tuple[int, int]] = None  # the step and the output tokens of an answer cut at max_tokens
        # the host of the latest answer, from the conversation so far (a loaded session or a resumed run counts too)
        host = next((m.extra["served_by"] for m in reversed(state.messages) if m.role == "assistant" and m.extra.get("served_by")), None)
        while True:
            holder.state = state
            effect = effects[0]
            if isinstance(effect, Finish):
                if setup.on_done is not None:  # saved whatever way the run ended: done, failed, cancelled or over budget
                    holder.extras = dict(await setup.on_done(state.messages))
                if effect.truncated:  # the answer was cut: the result says so, the event keeps its own schema
                    holder.stop = "truncated"
                if effect.invalid_output:  # likewise: the event says error, the result says why
                    holder.stop = "invalid_output"
                holder.output = effect.output
                if journal is not None:
                    journal.clear()
                    journal.snapshot = state
                    await journal.save("finished", stop=holder.stop or effect.stop, text=effect.text, error=effect.error)
                if effect.hit is not None:
                    yield publish(BudgetExceeded(kind=effect.hit.kind, limit=effect.hit.limit, used=effect.hit.used))
                yield publish(RunFinished(stop=effect.stop, text=effect.text, usage=state.usage, error=effect.error))
                return
            if cancel.is_cancelled:
                state, effects = step(state, Cancelled(), budget=budget)
                continue

            if isinstance(effect, CallModel):
                yield publish(ModelRequested(step=effect.step, model=self._model))
                shown = (self._tool_selector.visible(state.messages) if self._tool_selector is not None
                         else self._tool_specs)
                request = ModelRequest(model=self._model, messages=state.messages, system=self._system + setup.system_extra,
                                       tools=shown, max_tokens=self._max_tokens, stream=self._stream,
                                       cache_key=setup.cache_key or self._session_id or run_id)
                if setup.output is not None:
                    request = _ask_for_output(request, setup.output, effect.tool_choice)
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
                    served = response.extra.get("served_by")
                    if isinstance(served, str) and served:
                        if host is not None and served != host:  # another host: the cache of the last one is not here
                            yield publish(ServedByChanged(step=effect.step, before=host, after=served))
                        host = served
                    inp = ModelReturned(response=response, now=self._clock.now())
                    if response.stop_reason == "max_tokens":
                        cut = (effect.step, response.usage.output_tokens)
            elif isinstance(effect, RunTools):
                for call in effect.calls:
                    yield publish(ToolRequested(call_id=call.id, name=call.name, arguments=call.arguments))
                used = {call.name for call in effect.calls if call.name in self._tools}
                cleanups = [tool.cleanup for name in sorted(used)
                            if isinstance(tool := self._tools[name], Closable)]
                outcome = _Outcome()
                if journal is not None:
                    journal.snapshot = state
                children = Usage.zero()  # what child agents spent in this batch: it counts for this run too
                purse_token = PURSE.set(Purse(max_usd=budget.max_usd, spent=state.usage.cost_usd or 0.0))
                try:
                    async for event in self._drive(self._run_calls(effect.calls, journal), cancel, outcome, cleanups):
                        if isinstance(event, SubagentFinished):
                            children = children.plus(event.usage)
                        yield publish(event)
                finally:
                    PURSE.reset(purse_token)
                if outcome.cancelled:
                    inp = Cancelled()
                elif outcome.error is not None:
                    inp = Failed(error=_describe(outcome.error))
                elif journal is not None and journal.pending:
                    holder.extras = {"pending": tuple(PendingApproval(call=c, reason=r) for c, r in journal.pending)}
                    await journal.save("paused")
                    yield publish(RunPaused(call_ids=tuple(c.id for c, _ in journal.pending)))
                    return
                elif journal is not None:  # the journal holds every result of the batch, those of before a resume too
                    ordered = tuple(journal.done[call.id] for call in state.messages[-1].tool_calls)
                    inp = ToolsReturned(results=ordered, now=self._clock.now(), usage=children)
                else:
                    inp = ToolsReturned(results=outcome.value, now=self._clock.now(), usage=children)
            else:  # pragma: no cover - the loop only returns the three effects above
                raise TypeError(f"unknown effect {effect!r}")
            state, effects = step(state, inp, budget=budget, on_max_tokens=self._on_max_tokens,
                                  max_continuations=self._max_continuations, output=setup.output)
            note = getattr(effects[0], "note", None) if effects else None
            if note is not None:
                yield publish(OutputAccepted(step=note.step, source=note.source, rejected=note.rejected)
                              if note.accepted else
                              OutputRejected(step=note.step, attempt=note.rejected, source=note.source, errors=note.errors))
            if cut is not None:
                step_cut, output_tokens = cut
                cut = None
                yield publish(AnswerTruncated(step=step_cut, output_tokens=output_tokens,
                                              continuing=isinstance(effects[0], CallModel)))
            if journal is not None:
                journal.clear()
                journal.snapshot = state
                if not isinstance(effects[0], Finish):
                    await journal.save()

    # --- tools -----------------------------------------------------------------------------------------------------
    async def _run_calls(self, calls: tuple[ToolCallPart, ...], journal: Optional[_Journal] = None) -> tuple[Any, ...]:
        """Run every call at once. The results come back in the order of the calls, whatever order they finish in.

        With a journal, each call is written down when it begins and when it returns, and a call that asks to pause the run
        (``PauseRequested``) is put in the journal as pending instead of giving a result."""
        return tuple(await asyncio.gather(*(self._one_call(call, journal) for call in calls)))

    async def _one_call(self, call: ToolCallPart, journal: Optional[_Journal] = None) -> Optional[ToolResultPart]:
        started = self._clock.now()
        CALL_ID.set(call.id)  # each call runs in its own task: a tool that needs its call's id (delegate) reads it here
        if journal is not None:
            await journal.begin(call)
        try:
            result = await self._tool_call(call)
        except asyncio.CancelledError:
            raise
        except PauseRequested as pause:
            if journal is None:  # nobody can resume: a pause with no journal is a refusal
                result = ToolResultPart(call_id=call.id, content=str(pause), is_error=True)
            else:
                journal.paused(call, pause.reason)
                return None
        except Exception as e:  # a middleware that fails must not take the other tools down
            result = ToolResultPart(call_id=call.id, content=_describe(e), is_error=True)
        emit(ToolReturned(call_id=call.id, name=call.name, is_error=result.is_error,
                          duration_s=max(0.0, self._clock.now() - started)))
        if journal is not None:
            await journal.returned(call, result)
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
