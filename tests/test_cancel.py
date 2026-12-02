"""Cancelling a run: it stops at once, and what a tool holds is released."""
import asyncio
import time

import pytest

from aisdk.contract.errors import RunCancelled
from aisdk.core import Agent, CancelToken, FunctionTool
from aisdk.testkit import FakeModel, text_response, tool_call_response


def test_a_cancel_token_starts_clear_and_raises_only_after_it_is_cancelled():
    token = CancelToken()
    assert not token.is_cancelled
    token.raise_if_cancelled()
    token.cancel()
    token.cancel()
    assert token.is_cancelled
    with pytest.raises(RunCancelled):
        token.raise_if_cancelled()


def test_cancelling_while_a_tool_runs_stops_the_run_and_calls_the_cleanup_of_that_tool():
    log = []

    async def main():
        started = asyncio.Event()

        async def hang() -> str:
            """Hangs."""
            started.set()
            try:
                await asyncio.sleep(60)
            finally:
                log.append("tool unwound")
            return "never"

        async def release() -> None:
            log.append("cleanup")

        tool = FunctionTool(hang, name="hang", cleanup=release)
        model = FakeModel([tool_call_response(("hang", {}), text="trying"), text_response("not reached")])
        agent = Agent(model="fake/x", providers=[model], tools=[tool])
        token = CancelToken()
        task = asyncio.ensure_future(agent.run("go", cancel=token))
        await started.wait()
        token.cancel()
        return await asyncio.wait_for(task, timeout=2), model

    result, model = asyncio.run(main())
    assert result.stop == "cancelled"
    assert log == ["tool unwound", "cleanup"], "the tool is stopped first, then cleaned up"
    assert model.calls == 1, "the model was not called again"
    kinds = [e.type for e in result.events]
    assert kinds[-1] == "run_finished" and "tool_requested" in kinds and "tool_returned" not in kinds
    assert result.text == "trying", "the text said so far is kept"


def test_cancelling_while_the_model_is_answering_stops_the_run_at_once():
    async def main():
        model = FakeModel([text_response("late")], delay_s=5)
        agent = Agent(model="fake/x", providers=[model])
        token = CancelToken()
        asyncio.get_running_loop().call_later(0.05, token.cancel)
        started = time.monotonic()
        result = await asyncio.wait_for(agent.run("go", cancel=token), timeout=3)
        return result, model, time.monotonic() - started

    result, model, elapsed = asyncio.run(main())
    assert result.stop == "cancelled" and model.calls == 1
    assert elapsed < 2


def test_a_token_that_is_cancelled_before_the_run_stops_it_before_any_call():
    token = CancelToken()
    token.cancel()
    model = FakeModel([text_response("not reached")])
    result = asyncio.run(Agent(model="fake/x", providers=[model]).run("go", cancel=token))
    assert result.stop == "cancelled" and model.calls == 0
    assert [e.type for e in result.events] == ["run_started", "run_finished"]


def test_a_cleanup_that_fails_does_not_hide_the_cancel():
    async def main():
        started = asyncio.Event()

        async def hang() -> str:
            """Hangs."""
            started.set()
            await asyncio.sleep(60)
            return "never"

        async def bad_cleanup() -> None:
            raise RuntimeError("cleanup broke")

        tool = FunctionTool(hang, name="hang", cleanup=bad_cleanup)
        agent = Agent(model="fake/x", providers=[FakeModel([tool_call_response(("hang", {}))])], tools=[tool])
        token = CancelToken()
        task = asyncio.ensure_future(agent.run("go", cancel=token))
        await started.wait()
        token.cancel()
        return await asyncio.wait_for(task, timeout=2)

    assert asyncio.run(main()).stop == "cancelled"


def test_a_run_that_finishes_before_the_cancel_is_not_touched_by_it():
    token = CancelToken()
    model = FakeModel([text_response("done")])
    result = asyncio.run(Agent(model="fake/x", providers=[model]).run("go", cancel=token))
    token.cancel()
    assert result.stop == "completed" and result.text == "done"
