"""The hook pipeline: order, changing a call, blocking a call, and putting events in the stream."""
import asyncio

from aisdk.contract import ModelRequest, ModelResponse, TextPart, ToolResultPart, Usage
from aisdk.contract.events import Retrying
from aisdk.core import Agent, after, before, compose, emit, function_tool
from aisdk.testkit import FakeModel, text_response, tool_call_response


def run(coro):
    return asyncio.run(coro)


def recording(name, log):
    async def middleware(request, nxt):
        log.append(f"{name}:in")
        response = await nxt(request)
        log.append(f"{name}:out")
        return response
    return middleware


def test_the_first_middleware_is_the_outermost_so_before_runs_in_order_and_after_in_reverse():
    log = []

    async def terminal(request):
        log.append("call")
        return "answer"

    handler = compose([recording("A", log), recording("B", log), recording("C", log)], terminal)
    assert run(handler("request")) == "answer"
    assert log == ["A:in", "B:in", "C:in", "call", "C:out", "B:out", "A:out"]


def test_before_and_after_helpers_follow_the_same_order_and_may_be_sync_or_async():
    log = []

    async def terminal(request):
        log.append(f"call({request})")
        return "r"

    async def async_before(request):
        log.append("before:async")

    handler = compose([
        before(lambda request: log.append("before:A")),
        before(async_before),
        after(lambda request, response: log.append("after:B")),
        after(lambda request, response: log.append("after:A")),
    ], terminal)
    run(handler("q"))
    assert log == ["before:A", "before:async", "call(q)", "after:A", "after:B"]


def test_a_hook_that_returns_something_replaces_the_request_or_the_response_and_none_keeps_it():
    async def terminal(request):
        return request + "!"

    handler = compose([before(lambda r: r + "?"), after(lambda r, resp: resp.upper()), after(lambda r, resp: None)], terminal)
    assert run(handler("hi")) == "HI?!"


def test_a_model_hook_can_change_the_request_and_the_response():
    model = FakeModel([text_response("plain")])

    def shorter(request: ModelRequest) -> ModelRequest:
        return request.model_copy(update={"max_tokens": 77})

    def shout(request: ModelRequest, response: ModelResponse) -> ModelResponse:
        return response.model_copy(update={"content": (TextPart(text=response.text.upper()),)})

    agent = Agent(model="fake/x", providers=[model], middleware=[before(shorter), after(shout)])
    result = agent.run_sync("hi")
    assert model.requests[0].max_tokens == 77
    assert result.text == "PLAIN"


def test_a_model_hook_that_does_not_call_next_answers_in_place_of_the_model():
    async def canned(request, nxt):
        return ModelResponse(model=request.model, content=(TextPart(text="from the hook"),), usage=Usage(input_tokens=1))

    model = FakeModel([])
    result = Agent(model="fake/x", providers=[model], middleware=[canned]).run_sync("hi")
    assert result.text == "from the hook" and model.calls == 0


def test_a_tool_hook_can_block_a_call_and_the_tool_does_not_run():
    ran = []

    @function_tool
    def danger(target: str) -> str:
        """Dangerous."""
        ran.append(target)
        return "done"

    @function_tool
    def safe() -> str:
        """Safe."""
        ran.append("safe")
        return "fine"

    async def block_danger(call, nxt):
        if call.name == "danger":
            return ToolResultPart(call_id=call.id, content="blocked by policy", is_error=True)
        return await nxt(call)

    model = FakeModel([tool_call_response(("danger", {"target": "prod"}), ("safe", {})), text_response("ok")])
    agent = Agent(model="fake/x", providers=[model], tools=[danger, safe], tool_middleware=[block_danger])
    result = agent.run_sync("go")
    assert ran == ["safe"], "only the tool that was not blocked ran"
    parts = model.requests[1].messages[2].content
    assert (parts[0].content, parts[0].is_error) == ("blocked by policy", True)
    assert (parts[1].content, parts[1].is_error) == ("fine", False)
    returned = {e.name: e.is_error for e in result.events if e.type == "tool_returned"}
    assert returned == {"danger": True, "safe": False}


def test_tool_hooks_run_outermost_first():
    log = []

    @function_tool
    def ping() -> str:
        """Ping."""
        log.append("tool")
        return "pong"

    model = FakeModel([tool_call_response(("ping", {})), text_response("ok")])
    Agent(model="fake/x", providers=[model], tools=[ping],
          tool_middleware=[recording("A", log), recording("B", log)]).run_sync("go")
    assert log == ["A:in", "B:in", "tool", "B:out", "A:out"]


def test_a_hook_can_put_an_event_in_the_stream_and_the_runner_stamps_it():
    async def noisy(request, nxt):
        emit(Retrying(attempt=1, delay_s=0.1, error="made up"))
        return await nxt(request)

    result = Agent(model="fake/x", providers=[FakeModel([text_response("ok")])], middleware=[noisy]).run_sync("hi")
    kinds = [e.type for e in result.events]
    assert kinds == ["run_started", "model_requested", "retrying", "model_responded", "run_finished"]
    event = result.events[2]
    assert event.seq == 3 and event.run_id == result.run_id and event.ts > 0


def test_emitting_outside_a_run_does_nothing():
    emit(Retrying(attempt=1, delay_s=0.0, error="nobody listens"))
