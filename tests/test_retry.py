"""Retry: a growing pause, the provider's retry-after, a time limit per call, and no retry for errors that cannot be fixed."""
import asyncio
import time

import pytest

from aisdk.contract import RetryConfig
from aisdk.contract.errors import (
    AuthError, InvalidRequestError, ModelError, ModelTimeoutError, RateLimitError, ServerError,
)
from aisdk.core import Agent
from aisdk.core.retry import RetryMiddleware
from aisdk.testkit import FakeClock, FakeModel, text_response


def agent_with(model, config, clock=None):
    clock = clock or FakeClock()
    retry = RetryMiddleware(config, clock, jitter=lambda: 1.0)
    return Agent(model="fake/x", providers=[model], middleware=[retry], clock=clock), clock


def retrying(result):
    return [e for e in result.events if e.type == "retrying"]


def test_a_rate_limit_and_a_server_error_are_tried_again_with_a_pause_that_doubles():
    model = FakeModel([RateLimitError("slow down", status=429), ServerError("down", status=503), text_response("ok")])
    agent, clock = agent_with(model, RetryConfig(max_attempts=3, base_delay_s=1.0, max_delay_s=30.0))
    result = agent.run_sync("go")
    assert result.stop == "completed" and result.text == "ok" and model.calls == 3
    assert clock.sleeps == [1.0, 2.0]
    events = retrying(result)
    assert [(e.attempt, e.delay_s) for e in events] == [(1, 1.0), (2, 2.0)]
    assert "RateLimitError: slow down" in events[0].error and "ServerError" in events[1].error


def test_the_pause_never_goes_over_the_maximum():
    model = FakeModel([ServerError("1"), ServerError("2"), ServerError("3"), text_response("ok")])
    agent, clock = agent_with(model, RetryConfig(max_attempts=4, base_delay_s=10.0, max_delay_s=15.0))
    assert agent.run_sync("go").stop == "completed"
    assert clock.sleeps == [10.0, 15.0, 15.0]


def test_the_jitter_scales_the_pause():
    model = FakeModel([ServerError("1"), text_response("ok")])
    clock = FakeClock()
    retry = RetryMiddleware(RetryConfig(base_delay_s=4.0), clock, jitter=lambda: 0.5)
    Agent(model="fake/x", providers=[model], middleware=[retry], clock=clock).run_sync("go")
    assert clock.sleeps == [2.0]


def test_the_default_jitter_keeps_the_pause_between_half_and_all_of_the_backoff():
    clock = FakeClock()
    retry = RetryMiddleware(RetryConfig(base_delay_s=8.0), clock)
    for _ in range(20):
        model = FakeModel([ServerError("x"), text_response("ok")])
        Agent(model="fake/x", providers=[model], middleware=[retry], clock=clock).run_sync("go")
    assert clock.sleeps and all(4.0 <= s <= 8.0 for s in clock.sleeps)


def test_the_default_jitter_is_the_chance_the_clock_port_gives_and_stays_between_half_and_one():
    from aisdk.ports.clock import random_jitter

    assert RetryMiddleware()._jitter is random_jitter
    factors = [random_jitter() for _ in range(200)]
    assert all(0.5 <= f <= 1.0 for f in factors) and len(set(factors)) > 1


def test_the_retry_after_of_the_provider_is_waited_but_not_beyond_the_maximum():
    model = FakeModel([RateLimitError("slow", retry_after=7.0), text_response("ok")])
    agent, clock = agent_with(model, RetryConfig(base_delay_s=1.0, max_delay_s=30.0))
    agent.run_sync("go")
    assert clock.sleeps == [7.0]
    model = FakeModel([RateLimitError("slow", retry_after=500.0), text_response("ok")])
    agent, clock = agent_with(model, RetryConfig(base_delay_s=1.0, max_delay_s=20.0))
    agent.run_sync("go")
    assert clock.sleeps == [20.0]


def test_an_error_that_a_retry_cannot_fix_is_not_tried_again():
    for error in (InvalidRequestError("bad request", status=400), AuthError("no key", status=401)):
        model = FakeModel([error, text_response("never")])
        agent, clock = agent_with(model, RetryConfig(max_attempts=5))
        result = agent.run_sync("go")
        assert result.stop == "error" and type(error).__name__ in result.error
        assert model.calls == 1 and clock.sleeps == []


def test_an_error_that_is_not_a_model_error_is_not_tried_again():
    model = FakeModel([ValueError("a bug"), text_response("never")])
    agent, _ = agent_with(model, RetryConfig(max_attempts=5))
    result = agent.run_sync("go")
    assert result.stop == "error" and "ValueError" in result.error and model.calls == 1


def test_the_error_is_raised_when_the_attempts_are_used_up():
    model = FakeModel([ServerError("down")] * 5)
    agent, clock = agent_with(model, RetryConfig(max_attempts=3, base_delay_s=1.0))
    result = agent.run_sync("go")
    assert result.stop == "error" and "ServerError: down" in result.error
    assert model.calls == 3 and len(clock.sleeps) == 2


def test_one_attempt_means_no_retry():
    model = FakeModel([ServerError("down"), text_response("never")])
    agent, clock = agent_with(model, RetryConfig(max_attempts=1))
    assert agent.run_sync("go").stop == "error" and model.calls == 1 and clock.sleeps == []


class SlowThenQuick:
    """A provider whose first call hangs, to test the time limit."""

    provider_id = "fake"

    def __init__(self):
        self.calls = 0

    async def complete(self, request):
        self.calls += 1
        if self.calls == 1:
            await asyncio.sleep(5)
        return text_response("ok", model=request.model)

    async def stream(self, request):  # pragma: no cover - not used here
        raise NotImplementedError
        yield


def test_a_call_that_takes_too_long_is_cut_off_and_tried_again():
    model = SlowThenQuick()
    agent, _ = agent_with(model, RetryConfig(max_attempts=2, timeout_s=0.05))
    started = time.monotonic()
    result = agent.run_sync("go")
    assert time.monotonic() - started < 2
    assert result.stop == "completed" and model.calls == 2
    assert "ModelTimeoutError" in retrying(result)[0].error


def test_a_call_that_always_takes_too_long_ends_in_a_timeout_error():
    model = FakeModel([text_response("late")] * 3, delay_s=0.3)
    agent, _ = agent_with(model, RetryConfig(max_attempts=2, timeout_s=0.05))
    result = agent.run_sync("go")
    assert result.stop == "error" and "ModelTimeoutError" in result.error and model.calls == 2


def test_with_no_time_limit_a_slow_call_is_waited_for():
    model = FakeModel([text_response("late")], delay_s=0.1)
    agent, _ = agent_with(model, RetryConfig(timeout_s=None))
    assert agent.run_sync("go").text == "late"


def test_the_middleware_works_on_any_handler_not_only_a_model():
    calls = []

    async def flaky(request):
        calls.append(request)
        if len(calls) < 3:
            raise ServerError("again")
        return "fine"

    clock = FakeClock()
    retry = RetryMiddleware(RetryConfig(max_attempts=3, base_delay_s=1.0), clock, jitter=lambda: 1.0)
    assert asyncio.run(retry("request", flaky)) == "fine"
    assert calls == ["request"] * 3 and clock.sleeps == [1.0, 2.0]
    assert issubclass(ModelTimeoutError, ModelError)
    with pytest.raises(ValueError):
        RetryConfig(max_attempts=0)
