"""A tracer that turns the event stream of a run into OpenTelemetry spans.

One span for the run (``invoke_agent``), one child for each model call (``chat <model>``) and one for each tool
(``execute_tool <name>``). A retry, a fallback and a budget stop are events on the span they happened in. The names of
the attributes are in ``semconv``. Needs ``opentelemetry-api`` (``pip install aisdk[otel]``) unless you pass your own
tracer object and say how to make a parent context.
"""
from typing import Any, Callable, Optional

from aisdk.adapters import semconv
from aisdk.contract.errors import ConfigError
from aisdk.contract.events import (
    BudgetExceeded, Event, ModelFallback, ModelRequested, ModelResponded, Retrying, RunFinished, RunStarted,
    ToolRequested, ToolReturned,
)
from aisdk.contract.model import split_model

try:  # the API package is optional
    from opentelemetry import trace as _otel
except ImportError:  # pragma: no cover - exercised only where the extra is not installed
    _otel = None


def _ns(seconds: float) -> int:
    return int(seconds * 1_000_000_000)


def _error_status(description: str) -> Any:
    if _otel is None:  # pragma: no cover
        return ("ERROR", description)
    return _otel.Status(_otel.StatusCode.ERROR, description)


class _Run:
    """The spans of one run that are still open."""

    def __init__(self, agent: Any) -> None:
        self.agent = agent
        self.model: Any = None
        self.tools: dict[str, Any] = {}


class OtelTracer:
    """Reads events (it is a ``Tracer``) and writes spans.

    Args:
        tracer: an OpenTelemetry tracer. By default ``opentelemetry.trace.get_tracer("aisdk")``, which writes to
            whatever SDK and exporter the application set up.
        context_for: makes the context in which a child span starts, given its parent span. The default uses
            OpenTelemetry's own ``set_span_in_context``.
    """

    def __init__(self, tracer: Any = None, *, context_for: Optional[Callable[[Any], Any]] = None) -> None:
        if tracer is None or context_for is None:
            if _otel is None:
                raise ConfigError("OpenTelemetry is not installed: pip install aisdk[otel], or pass tracer= and context_for=")
        self._tracer = tracer if tracer is not None else _otel.get_tracer("aisdk")
        self._context_for = context_for or _otel.set_span_in_context
        self._runs: dict[str, _Run] = {}

    # --- helpers ---------------------------------------------------------------------------------------------------
    def _start(self, name: str, event: Event, attributes: dict[str, Any], parent: Any = None) -> Any:
        context = self._context_for(parent) if parent is not None else None
        return self._tracer.start_span(name, context=context, attributes=attributes, start_time=_ns(event.ts))

    @staticmethod
    def _end(span: Any, event: Event) -> None:
        span.end(end_time=_ns(event.ts))

    def _current(self, run: _Run) -> Any:
        return run.model if run.model is not None else run.agent

    # --- the reader ------------------------------------------------------------------------------------------------
    def on_event(self, event: Event) -> None:
        """Handle one event. Events of one run arrive in order; runs may overlap."""
        if isinstance(event, RunStarted):
            span = self._start(semconv.OP_AGENT, event, {semconv.OPERATION_NAME: semconv.OP_AGENT,
                                                         semconv.RUN_ID: event.run_id})
            self._runs[event.run_id] = _Run(span)
            return
        run = self._runs.get(event.run_id)
        if run is None:
            return
        if isinstance(event, ModelRequested):
            provider, name = split_model(event.model)
            run.model = self._start(f"{semconv.OP_CHAT} {name}", event, {
                semconv.OPERATION_NAME: semconv.OP_CHAT, semconv.PROVIDER_NAME: provider,
                semconv.REQUEST_MODEL: name, semconv.STEP: event.step}, parent=run.agent)
        elif isinstance(event, ModelResponded) and run.model is not None:
            usage = event.usage
            attributes = {
                semconv.RESPONSE_MODEL: split_model(event.model)[1],
                semconv.RESPONSE_FINISH_REASONS: [event.stop_reason],
                semconv.USAGE_INPUT_TOKENS: usage.input_tokens, semconv.USAGE_OUTPUT_TOKENS: usage.output_tokens,
                semconv.USAGE_CACHE_READ_TOKENS: usage.cache_read_tokens,
                semconv.USAGE_CACHE_WRITE_TOKENS: usage.cache_write_tokens,
            }
            if usage.cost_usd is not None:
                attributes[semconv.COST_USD] = usage.cost_usd
            if usage.cache_hit_rate is not None:
                attributes[semconv.CACHE_HIT_RATE] = usage.cache_hit_rate
            for key, value in attributes.items():
                run.model.set_attribute(key, value)
            self._end(run.model, event)
            run.model = None
        elif isinstance(event, Retrying):
            self._current(run).add_event(semconv.EVENT_RETRY, attributes={
                "attempt": event.attempt, "delay_s": event.delay_s, "error": event.error}, timestamp=_ns(event.ts))
        elif isinstance(event, ModelFallback):
            self._current(run).add_event(semconv.EVENT_FALLBACK, attributes={
                "from_model": event.from_model, "to_model": event.to_model, "reason": event.reason},
                timestamp=_ns(event.ts))
        elif isinstance(event, ToolRequested):
            run.tools[event.call_id] = self._start(f"{semconv.OP_TOOL} {event.name}", event, {
                semconv.OPERATION_NAME: semconv.OP_TOOL, semconv.TOOL_NAME: event.name,
                semconv.TOOL_CALL_ID: event.call_id}, parent=run.agent)
        elif isinstance(event, ToolReturned):
            span = run.tools.pop(event.call_id, None)
            if span is not None:
                span.set_attribute(semconv.TOOL_DURATION_S, event.duration_s)
                if event.is_error:
                    span.set_attribute(semconv.ERROR_TYPE, "tool_error")
                    span.set_status(_error_status("the tool returned an error"))
                self._end(span, event)
        elif isinstance(event, BudgetExceeded):
            run.agent.add_event(semconv.EVENT_BUDGET, attributes={
                "kind": event.kind, "limit": event.limit, **({"used": event.used} if event.used is not None else {})},
                timestamp=_ns(event.ts))
        elif isinstance(event, RunFinished):
            self._finish(run, event)
            del self._runs[event.run_id]

    def _finish(self, run: _Run, event: RunFinished) -> None:
        """End every span still open, then the span of the run, with the totals."""
        for span in [run.model, *run.tools.values()]:
            if span is not None:
                span.set_attribute(semconv.UNFINISHED, True)
                self._end(span, event)
        usage = event.usage
        run.agent.set_attribute(semconv.RUN_STOP, event.stop)
        run.agent.set_attribute(semconv.USAGE_INPUT_TOKENS, usage.input_tokens)
        run.agent.set_attribute(semconv.USAGE_OUTPUT_TOKENS, usage.output_tokens)
        run.agent.set_attribute(semconv.USAGE_CACHE_READ_TOKENS, usage.cache_read_tokens)
        run.agent.set_attribute(semconv.USAGE_CACHE_WRITE_TOKENS, usage.cache_write_tokens)
        if usage.cost_usd is not None:
            run.agent.set_attribute(semconv.COST_USD, usage.cost_usd)
        if event.stop == "error":
            kind = (event.error or "error").split(":", 1)[0]
            run.agent.set_attribute(semconv.ERROR_TYPE, kind)
            run.agent.set_status(_error_status(event.error or "the run failed"))
        self._end(run.agent, event)
