"""The fallback chain: the next model takes over when one gives up, and the record says which one answered."""
import asyncio

from aisdk.contract import RetryConfig
from aisdk.contract.errors import AuthError, InvalidRequestError, RateLimitError, ServerError
from aisdk.core import Agent, function_tool
from aisdk.core.fallback import FallbackMiddleware
from aisdk.core.retry import RetryMiddleware
from aisdk.testkit import FakeClock, FakeModel, text_response, tool_call_response


def build(primary, others, chain, attempts=2, tools=()):
    clock = FakeClock()
    retry = RetryMiddleware(RetryConfig(max_attempts=attempts, base_delay_s=1.0), clock, jitter=lambda: 1.0)
    providers = [primary, *others]
    agent = Agent(model=f"{primary.provider_id}/main", providers=providers, tools=tools,
                  middleware=[FallbackMiddleware(chain), retry], clock=clock)
    return agent


def test_when_the_attempts_of_the_first_model_are_used_up_the_next_model_answers_and_the_record_says_which():
    a = FakeModel([ServerError("a is down")] * 5, provider_id="a")
    b = FakeModel([text_response("from b")], provider_id="b")
    result = build(a, [b], ["b/backup"], attempts=3).run_sync("go")
    assert result.stop == "completed" and result.text == "from b"
    assert a.calls == 3 and b.calls == 1
    kinds = [e.type for e in result.events]
    assert kinds == ["run_started", "model_requested", "retrying", "retrying", "model_fallback", "model_responded",
                     "run_finished"]
    fallback = next(e for e in result.events if e.type == "model_fallback")
    assert (fallback.from_model, fallback.to_model) == ("a/main", "b/backup")
    assert "ServerError: a is down" in fallback.reason
    answered = next(e for e in result.events if e.type == "model_responded")
    assert answered.model == "b/backup", "the event names the model that really answered"
    assert b.requests[0].model == "b/backup"


def test_a_refused_credential_moves_on_to_the_next_model_without_a_retry():
    a = FakeModel([AuthError("no key", status=401)], provider_id="a")
    b = FakeModel([text_response("from b")], provider_id="b")
    result = build(a, [b], ["b/backup"]).run_sync("go")
    assert result.text == "from b" and a.calls == 1


def test_an_invalid_request_is_not_passed_on_because_the_next_model_would_refuse_it_too():
    a = FakeModel([InvalidRequestError("bad request", status=400)], provider_id="a")
    b = FakeModel([text_response("never")], provider_id="b")
    result = build(a, [b], ["b/backup"]).run_sync("go")
    assert result.stop == "error" and "InvalidRequestError" in result.error
    assert b.calls == 0
    assert not any(e.type == "model_fallback" for e in result.events)


def test_when_every_model_fails_the_run_ends_with_the_last_error_and_one_fallback_event_per_hand_over():
    a = FakeModel([ServerError("a")] * 3, provider_id="a")
    b = FakeModel([RateLimitError("b")] * 3, provider_id="b")
    c = FakeModel([ServerError("c is down")] * 3, provider_id="c")
    result = build(a, [b, c], ["b/x", "c/y"]).run_sync("go")
    assert result.stop == "error" and "ServerError: c is down" in result.error
    assert [(e.from_model, e.to_model) for e in result.events if e.type == "model_fallback"] == [
        ("a/main", "b/x"), ("b/x", "c/y")]
    assert (a.calls, b.calls, c.calls) == (2, 2, 2)


def test_a_model_listed_twice_is_tried_once():
    a = FakeModel([ServerError("a")] * 2, provider_id="a")
    b = FakeModel([ServerError("b")] * 2, provider_id="b")
    result = build(a, [b], ["a/main", "b/x", "b/x"]).run_sync("go")
    assert result.stop == "error"
    assert [e.to_model for e in result.events if e.type == "model_fallback"] == ["b/x"]
    assert b.calls == 2, "two attempts, one model"


def test_each_model_call_starts_again_at_the_first_model():
    @function_tool
    def ping() -> str:
        """Ping."""
        return "pong"

    a = FakeModel([text_response("a again")], provider_id="a", fail_on={1: ServerError("blip")})
    b = FakeModel([tool_call_response(("ping", {}))], provider_id="b")
    result = build(a, [b], ["b/backup"], attempts=1, tools=[ping]).run_sync("go")
    assert result.text == "a again" and result.steps == 2
    assert a.calls == 2 and b.calls == 1, "the second call went back to the first model"
    answered = [e.model for e in result.events if e.type == "model_responded"]
    assert answered == ["b/backup", "a/main"]


def test_the_middleware_passes_a_good_call_straight_through():
    calls = []

    async def handler(request):
        calls.append(request)
        return "answer"

    class Request:
        model = "a/main"

    assert asyncio.run(FallbackMiddleware(["b/x"])(Request(), handler)) == "answer"
    assert len(calls) == 1
