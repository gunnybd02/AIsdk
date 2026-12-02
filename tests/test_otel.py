"""The OpenTelemetry tracer: the events of a run become spans with the right parents, attributes, events and status."""
import asyncio
import re
from pathlib import Path

import pytest

trace = pytest.importorskip("opentelemetry.trace")

from aisdk.adapters import semconv  # noqa: E402
from aisdk.adapters.otel import OtelTracer  # noqa: E402
from aisdk.contract import Budget, Usage  # noqa: E402
from aisdk.contract.errors import InvalidRequestError, ServerError  # noqa: E402
from aisdk.contract.events import ModelRequested  # noqa: E402
from aisdk.core import Agent, CancelToken, FunctionTool, function_tool  # noqa: E402
from aisdk.core.fallback import FallbackMiddleware  # noqa: E402
from aisdk.core.retry import RetryMiddleware  # noqa: E402
from aisdk.contract import RetryConfig  # noqa: E402
from aisdk.testkit import FakeClock, FakeModel, text_response, tool_call_response  # noqa: E402


class FakeSpan(trace.Span):
    """A span that remembers what was done to it."""

    def __init__(self, name, context, attributes, start_time):
        self.name, self.context, self.start_time = name, context, start_time
        self.attributes = dict(attributes or {})
        self.events, self.status, self.end_time = [], None, None

    def set_attribute(self, key, value):
        self.attributes[key] = value

    def set_attributes(self, attributes):
        self.attributes.update(attributes)

    def add_event(self, name, attributes=None, timestamp=None):
        self.events.append((name, dict(attributes or {}), timestamp))

    def set_status(self, status, description=None):
        self.status = status

    def end(self, end_time=None):
        self.end_time = end_time

    def update_name(self, name):
        self.name = name

    def is_recording(self):
        return self.end_time is None

    def record_exception(self, *args, **kwargs):
        pass

    def get_span_context(self):
        return trace.INVALID_SPAN_CONTEXT

    @property
    def parent(self):
        return trace.get_current_span(self.context) if self.context is not None else None


class FakeTracer:
    def __init__(self):
        self.spans = []

    def start_span(self, name, context=None, attributes=None, start_time=None, **_):
        span = FakeSpan(name, context, attributes, start_time)
        self.spans.append(span)
        return span


def ns(seconds):
    return int(seconds * 1_000_000_000)


@function_tool
def ping() -> str:
    """Ping."""
    return "pong"


def run_traced(model, **kwargs):
    tracer = FakeTracer()
    agent = Agent(model="a/main", providers=[model], tracers=[OtelTracer(tracer)], **kwargs)
    return agent.run_sync("go"), tracer


def by_name(tracer, prefix):
    return [s for s in tracer.spans if s.name.startswith(prefix)]


def test_a_run_becomes_a_span_for_the_run_and_a_child_for_each_model_call_and_each_tool():
    usage = Usage(input_tokens=100, output_tokens=10, cache_read_tokens=60, cache_write_tokens=20, cost_usd=0.5)
    model = FakeModel([tool_call_response(("ping", {}), usage=usage), text_response("done", usage=usage)], provider_id="a")
    result, tracer = run_traced(model, tools=[ping])
    run_span, chat1, tool, chat2 = tracer.spans
    assert [s.name for s in tracer.spans] == ["invoke_agent", "chat main", "execute_tool ping", "chat main"]
    assert run_span.parent is None
    assert chat1.parent is run_span and tool.parent is run_span and chat2.parent is run_span
    assert all(s.end_time is not None and s.end_time >= s.start_time for s in tracer.spans)

    assert chat1.attributes[semconv.OPERATION_NAME] == "chat" and chat1.attributes[semconv.PROVIDER_NAME] == "a"
    assert chat1.attributes[semconv.REQUEST_MODEL] == "main" and chat1.attributes[semconv.RESPONSE_MODEL] == "main"
    assert chat1.attributes[semconv.RESPONSE_FINISH_REASONS] == ["tool_use"] and chat1.attributes[semconv.STEP] == 1
    assert chat1.attributes[semconv.USAGE_INPUT_TOKENS] == 100 and chat1.attributes[semconv.USAGE_OUTPUT_TOKENS] == 10
    assert chat1.attributes[semconv.USAGE_CACHE_READ_TOKENS] == 60 and chat1.attributes[semconv.USAGE_CACHE_WRITE_TOKENS] == 20
    assert chat1.attributes[semconv.COST_USD] == 0.5 and chat1.attributes[semconv.CACHE_HIT_RATE] == pytest.approx(0.6)
    assert chat2.attributes[semconv.RESPONSE_FINISH_REASONS] == ["end_turn"] and chat2.attributes[semconv.STEP] == 2

    assert tool.attributes[semconv.OPERATION_NAME] == "execute_tool" and tool.attributes[semconv.TOOL_NAME] == "ping"
    assert tool.attributes[semconv.TOOL_CALL_ID] == "call_1" and semconv.TOOL_DURATION_S in tool.attributes
    assert tool.status is None

    assert run_span.attributes[semconv.RUN_ID] == result.run_id and run_span.attributes[semconv.RUN_STOP] == "completed"
    assert run_span.attributes[semconv.USAGE_INPUT_TOKENS] == 200 and run_span.attributes[semconv.USAGE_OUTPUT_TOKENS] == 20
    assert run_span.attributes[semconv.COST_USD] == 1.0
    assert run_span.status is None
    assert run_span.end_time == max(s.end_time for s in tracer.spans), "the run span ends last"


def test_spans_start_and_end_at_the_time_of_the_events_not_the_time_of_the_tracer():
    model = FakeModel([text_response("ok")], provider_id="a")
    result, tracer = run_traced(model)
    requested = next(e for e in result.events if e.type == "model_requested")
    responded = next(e for e in result.events if e.type == "model_responded")
    chat = by_name(tracer, "chat")[0]
    assert chat.start_time == ns(requested.ts) and chat.end_time == ns(responded.ts)
    assert tracer.spans[0].start_time == ns(result.events[0].ts) and tracer.spans[0].end_time == ns(result.events[-1].ts)


def test_a_retry_and_a_fallback_are_events_on_the_model_call_they_happened_in():
    clock = FakeClock()
    a = FakeModel([ServerError("a is down")] * 3, provider_id="a")
    b = FakeModel([text_response("from b")], provider_id="b")
    retry = RetryMiddleware(RetryConfig(max_attempts=2, base_delay_s=1.0), clock, jitter=lambda: 1.0)
    tracer = FakeTracer()
    agent = Agent(model="a/main", providers=[a, b], middleware=[FallbackMiddleware(["b/backup"]), retry], clock=clock,
                  tracers=[OtelTracer(tracer)])
    agent.run_sync("go")
    (chat,) = by_name(tracer, "chat")
    names = [name for name, _, _ in chat.events]
    assert names == [semconv.EVENT_RETRY, semconv.EVENT_FALLBACK]
    assert chat.events[0][1] == {"attempt": 1, "delay_s": 1.0, "error": "ServerError: a is down"}
    assert chat.events[1][1]["from_model"] == "a/main" and chat.events[1][1]["to_model"] == "b/backup"
    assert chat.attributes[semconv.RESPONSE_MODEL] == "backup", "the span names the model that answered"
    assert chat.attributes[semconv.REQUEST_MODEL] == "main"


def test_a_tool_that_returns_an_error_marks_its_span_as_an_error():
    @function_tool
    def boom() -> str:
        """Fails."""
        raise ValueError("kaput")

    model = FakeModel([tool_call_response(("boom", {})), text_response("sorry")], provider_id="a")
    result, tracer = run_traced(model, tools=[boom])
    (tool,) = by_name(tracer, "execute_tool")
    assert tool.status.status_code == trace.StatusCode.ERROR
    assert tool.attributes[semconv.ERROR_TYPE] == "tool_error"
    assert tracer.spans[0].status is None, "the run itself went well"


def test_a_run_that_fails_marks_the_run_span_and_closes_the_call_that_was_open():
    model = FakeModel([InvalidRequestError("bad request", status=400)], provider_id="a")
    result, tracer = run_traced(model)
    run_span, chat = tracer.spans
    assert result.stop == "error"
    assert run_span.status.status_code == trace.StatusCode.ERROR and "bad request" in run_span.status.description
    assert run_span.attributes[semconv.ERROR_TYPE] == "InvalidRequestError" and run_span.attributes[semconv.RUN_STOP] == "error"
    assert chat.end_time is not None and chat.attributes[semconv.UNFINISHED] is True


def test_a_budget_stop_is_an_event_on_the_run_span():
    model = FakeModel([tool_call_response(("ping", {}), text="working")] * 3, provider_id="a")
    result, tracer = run_traced(model, tools=[ping], budget=Budget(max_steps=1))
    run_span = tracer.spans[0]
    assert run_span.attributes[semconv.RUN_STOP] == "budget"
    (event,) = run_span.events
    assert event[0] == semconv.EVENT_BUDGET and event[1] == {"kind": "steps", "limit": 1, "used": 1}
    assert by_name(tracer, "execute_tool") == [], "the tool was not run"


def test_a_cancelled_run_closes_the_tool_span_that_was_open():
    async def main():
        started = asyncio.Event()

        async def hang() -> str:
            """Hangs."""
            started.set()
            await asyncio.sleep(60)
            return "never"

        tracer = FakeTracer()
        agent = Agent(model="a/main", providers=[FakeModel([tool_call_response(("hang", {}))], provider_id="a")],
                      tools=[FunctionTool(hang, name="hang")], tracers=[OtelTracer(tracer)])
        token = CancelToken()
        task = asyncio.ensure_future(agent.run("go", cancel=token))
        await started.wait()
        token.cancel()
        return await asyncio.wait_for(task, timeout=2), tracer

    result, tracer = asyncio.run(main())
    (tool,) = by_name(tracer, "execute_tool")
    assert result.stop == "cancelled" and tool.end_time is not None and tool.attributes[semconv.UNFINISHED] is True
    assert tracer.spans[0].attributes[semconv.RUN_STOP] == "cancelled" and tracer.spans[0].status is None


def test_two_runs_at_the_same_time_with_one_tracer_keep_their_spans_apart():
    async def main():
        tracer = FakeTracer()
        otel = OtelTracer(tracer)
        agents = [Agent(model="a/main", providers=[FakeModel([tool_call_response(("ping", {})), text_response("ok")],
                                                              provider_id="a")], tools=[ping], tracers=[otel])
                  for _ in range(2)]
        await asyncio.gather(*(agent.run("go") for agent in agents))
        return tracer

    tracer = asyncio.run(main())
    runs = by_name(tracer, "invoke_agent")
    assert len(runs) == 2 and len(tracer.spans) == 8
    assert runs[0].attributes[semconv.RUN_ID] != runs[1].attributes[semconv.RUN_ID]
    for span in tracer.spans:
        if span.name != "invoke_agent":
            assert span.parent in runs
    assert sorted(len([s for s in tracer.spans if s.parent is run]) for run in runs) == [3, 3]


def test_a_custom_way_to_make_the_parent_context_is_used_and_an_event_of_an_unknown_run_is_ignored():
    tracer = FakeTracer()
    otel = OtelTracer(tracer, context_for=lambda span: ("my context", span))
    agent = Agent(model="a/main", providers=[FakeModel([text_response("ok")], provider_id="a")], tracers=[otel])
    agent.run_sync("go")
    assert by_name(tracer, "chat")[0].context[0] == "my context"
    otel.on_event(ModelRequested(step=1, model="a/main", run_id="nobody", seq=1, ts=1.0))
    assert len(tracer.spans) == 2


def test_the_default_tracer_of_opentelemetry_can_be_used_without_any_setup():
    result = Agent(model="a/main", providers=[FakeModel([text_response("ok")], provider_id="a")],
                   tracers=[OtelTracer()]).run_sync("go")
    assert result.stop == "completed"


def test_the_names_of_the_attributes_are_written_in_one_place_only():
    source = Path(__file__).resolve().parents[1] / "src" / "aisdk" / "adapters"
    for path in source.glob("*.py"):
        if path.name == "semconv.py":
            continue
        assert not re.findall(r"[\"'](?:gen_ai|aisdk)\.", path.read_text(encoding="utf-8")), f"{path.name} spells an attribute name"
    text = (source / "semconv.py").read_text(encoding="utf-8")
    assert "gen_ai.usage.input_tokens" in text and "Development" in text
