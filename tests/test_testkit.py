"""The test kit: the scripted model, the clock that does not wait, and the shared check of the model port."""
import asyncio
import time

import pytest

from aisdk.contract import ModelRequest, Message, ModelResponse, TextPart, Usage
from aisdk.contract.errors import RateLimitError, ServerError
from aisdk.ports import Clock, ModelProvider
from aisdk.testkit import FakeClock, FakeModel, check_model_provider, text_response, tool_call_response


def request(text: str = "hi", model: str = "fake/x") -> ModelRequest:
    return ModelRequest(model=model, messages=(Message.user(text),))


def run(coro):
    return asyncio.run(coro)


def test_the_scripted_model_answers_in_order_and_records_every_request():
    model = FakeModel([text_response("one"), text_response("two"), tool_call_response(("f", {"a": 1}))])
    first, second, third = run(model.complete(request("a"))), run(model.complete(request("b"))), run(model.complete(request("c")))
    assert (first.text, second.text) == ("one", "two")
    assert third.tool_calls[0].name == "f" and third.tool_calls[0].arguments == {"a": 1}
    assert third.stop_reason == "tool_use"
    assert [r.messages[0].text for r in model.requests] == ["a", "b", "c"]
    assert model.calls == 3
    assert first.model == "fake/x", "the answer names the model that was asked"
    assert isinstance(model, ModelProvider)


def test_the_scripted_model_keeps_a_model_name_that_the_script_sets():
    model = FakeModel([text_response("one", model="fake/other")])
    assert run(model.complete(request())).model == "fake/other"


def test_the_scripted_model_says_so_when_the_script_is_used_up():
    model = FakeModel([text_response("only")])
    run(model.complete(request()))
    with pytest.raises(AssertionError, match="used up"):
        run(model.complete(request()))


def test_the_scripted_model_fails_on_the_calls_it_was_told_to():
    model = FakeModel([text_response("fine")], fail_on={1: RateLimitError("slow", status=429), 2: ServerError("down")})
    with pytest.raises(RateLimitError):
        run(model.complete(request()))
    with pytest.raises(ServerError):
        run(model.complete(request()))
    assert run(model.complete(request())).text == "fine", "failed calls did not use up the script"
    assert model.calls == 3


def test_an_exception_in_the_script_is_raised_at_its_turn():
    model = FakeModel([text_response("ok"), ServerError("boom"), text_response("again")])
    assert run(model.complete(request())).text == "ok"
    with pytest.raises(ServerError):
        run(model.complete(request()))
    assert run(model.complete(request())).text == "again"


def test_the_scripted_model_can_be_slow_for_a_timeout_test():
    model = FakeModel([text_response("late")], delay_s=0.2)
    started = time.monotonic()
    run(model.complete(request()))
    assert time.monotonic() - started >= 0.15


def test_the_scripted_model_streams_text_then_tool_calls_then_done():
    model = FakeModel([tool_call_response(("search", {"q": "x"}), ("fetch", {}), text="looking", usage=Usage(input_tokens=3))])

    async def collect():
        return [chunk async for chunk in model.stream(request())]

    chunks = run(collect())
    assert [c.type for c in chunks] == ["text_delta", "tool_call_delta", "tool_call_delta", "done"]
    assert chunks[0].text == "looking"
    assert (chunks[1].index, chunks[1].name, chunks[1].arguments_delta) == (0, "search", '{"q": "x"}')
    assert chunks[2].index == 1
    assert chunks[-1].response.usage.input_tokens == 3


def test_the_fake_clock_moves_time_forward_instead_of_waiting():
    clock = FakeClock(start=10.0)
    started = time.monotonic()
    run(clock.sleep(30))
    assert time.monotonic() - started < 1
    assert clock.now() == 40.0 and clock.sleeps == [30]
    clock.advance(5)
    assert clock.now() == 45.0 and clock.wall_time() == 45.0
    assert isinstance(clock, Clock)


def suite_args():
    return dict(expected_text="pong", expected_tool="search", expected_args={"q": "x"})


def test_the_shared_model_check_passes_for_the_scripted_model():
    script = [text_response("pong"), tool_call_response(("search", {"q": "x"})), text_response("pong")]
    run(check_model_provider(FakeModel(script), request("ping"), request("find x"), **suite_args()))


def test_the_shared_model_check_fails_for_a_provider_that_breaks_the_port():
    wrong_text = FakeModel([text_response("nope"), tool_call_response(("search", {"q": "x"})), text_response("pong")])
    with pytest.raises(AssertionError, match="text answer"):
        run(check_model_provider(wrong_text, request("ping"), request("find x"), **suite_args()))
    wrong_tool = FakeModel([text_response("pong"), tool_call_response(("other", {})), text_response("pong")])
    with pytest.raises(AssertionError, match="tool call is"):
        run(check_model_provider(wrong_tool, request("ping"), request("find x"), **suite_args()))
    bad_id = FakeModel([], provider_id="a/b")
    with pytest.raises(AssertionError, match="provider_id"):
        run(check_model_provider(bad_id, request("ping"), request("find x"), **suite_args()))

    class StopsTooEarly(FakeModel):
        async def complete(self, req):
            return ModelResponse(model=req.model, content=(TextPart(text="pong"),), stop_reason="max_tokens")

    with pytest.raises(AssertionError, match="stop reason"):
        run(check_model_provider(StopsTooEarly(), request("ping"), request("find x"), **suite_args()))
