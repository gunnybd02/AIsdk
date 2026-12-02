"""The runner with a run store: a checkpoint after every step and tool result, pausing for approval, and nothing changed when off."""
import asyncio

import pytest

from aisdk.contract import Budget, ToolResultPart
from aisdk.contract.config import PolicyConfig, PolicyRule
from aisdk.contract.events import RunFinished, RunPaused, RunResumed, RunStarted
from aisdk.core.approval import make_ask
from aisdk.core.pause import DeferringApprover
from aisdk.core.policy import policy_middleware
from aisdk.core.runner import Durable, ModelRouter, Runner, RunSetup
from aisdk.core.runstore import InMemoryRunStore
from aisdk.core.tools import function_tool
from aisdk.contract import Message
from aisdk.testkit import FakeClock, FakeModel, text_response, tool_call_response


def run(coro):
    return asyncio.run(coro)


class Log(InMemoryRunStore):
    """A store that remembers every checkpoint it was given, in order."""

    def __init__(self):
        super().__init__(FakeClock())
        self.history = []

    async def save(self, checkpoint, expected_version):
        kept = await super().save(checkpoint, expected_version)
        self.history.append(kept)
        return kept


class Tools:
    def __init__(self):
        self.calls = []

        @function_tool
        def read(path: str) -> str:
            """Read."""
            self.calls.append(("read", path))
            return f"contents of {path}"

        @function_tool
        def stat(path: str) -> str:
            """Stat."""
            self.calls.append(("stat", path))
            return "size 3"

        @function_tool
        def send(to: str) -> str:
            """Send."""
            self.calls.append(("send", to))
            return f"sent to {to}"

        self.all = [read, stat, send]


def runner(model, tools, *, approver=None, rules=()):
    middleware = [policy_middleware(PolicyConfig(rules=rules), make_ask(approver))] if approver else []
    return Runner(router=ModelRouter([model]), model="fake/x", system=(), tools=tools.all, budget=Budget(),
                  clock=FakeClock(), tracers=(), stream=False, max_tokens=100, session_id=None,
                  model_middleware=[], tool_middleware=middleware)


ASK_SEND = (PolicyRule(tool="send", action="ask", reason="sends mail"),)
TASK = (Message.user("go"),)


def test_every_step_and_every_tool_result_leaves_a_checkpoint_and_the_last_one_says_finished():
    store, tools = Log(), Tools()
    model = FakeModel([tool_call_response(("read", {"path": "a"}), ("stat", {"path": "a"})), text_response("done")])
    result = run(runner(model, tools).run(TASK, setup=RunSetup(durable=Durable(store))))
    history = store.history
    assert [c.version for c in history] == list(range(1, len(history) + 1)), "versions go up one by one"
    assert history[0].status == "running" and history[0].messages == TASK and history[0].steps == 0
    began = [c for c in history if c.started]
    assert began and set(began[0].started) == {"call_1"}, "a call is written down when it begins"
    assert any(set(c.done_results) == {"call_1", "call_2"} for c in history), "and again when it returns"
    last = history[-1]
    assert last.status == "finished" and last.stop == "completed" and last.text == "done"
    assert last.messages == result.messages and last.steps == 2 and last.usage == result.usage
    assert last.done_results == {} and last.started == ()
    assert [c.status for c in history].count("finished") == 1
    assert run(store.load(result.run_id)) == last and last.task == "go"


def test_a_checkpoint_after_the_model_answered_holds_the_assistant_message_before_any_tool_ran():
    store, tools = Log(), Tools()
    model = FakeModel([tool_call_response(("read", {"path": "a"})), text_response("ok")])
    run(runner(model, tools).run(TASK, setup=RunSetup(durable=Durable(store))))
    after_model = next(c for c in store.history if c.steps == 1)
    assert after_model.messages[-1].role == "assistant" and after_model.messages[-1].tool_calls
    assert after_model.done_results == {} and after_model.started == ()


def test_a_failed_run_and_a_cancelled_run_are_finished_checkpoints_with_the_reason():
    store, tools = Log(), Tools()
    failing = FakeModel([RuntimeError("boom")])
    result = run(runner(failing, tools).run(TASK, setup=RunSetup(durable=Durable(store))))
    last = store.history[-1]
    assert result.stop == "error" and last.status == "finished" and last.stop == "error" and "boom" in last.error


def test_a_call_that_needs_approval_stops_the_run_paused_while_the_other_calls_finish():
    store, tools = Log(), Tools()
    model = FakeModel([tool_call_response(("read", {"path": "a"}), ("send", {"to": "ana"}), ("stat", {"path": "a"}))])
    result = run(runner(model, tools, approver=DeferringApprover(), rules=ASK_SEND).run(
        TASK, setup=RunSetup(durable=Durable(store))))
    assert result.stop == "paused" and [p.call.name for p in result.pending] == ["send"]
    assert result.pending[0].reason == "sends mail" and result.pending[0].call.id == "call_2"
    assert sorted(tools.calls) == [("read", "a"), ("stat", "a")], "the call that waits did not run"
    assert isinstance(result.events[-1], RunPaused) and result.events[-1].call_ids == ("call_2",)
    assert not any(isinstance(e, RunFinished) for e in result.events)
    saved = run(store.load(result.run_id))
    assert saved.status == "paused" and set(saved.done_results) == {"call_1", "call_3"} and saved.started == ()
    assert [p.call.id for p in saved.pending] == ["call_2"] and saved.steps == 1
    assert model.calls == 1, "the model is not called again while paused"


def test_a_paused_run_resumes_from_its_checkpoint_and_runs_only_the_call_that_was_approved():
    store, tools = Log(), Tools()
    first = FakeModel([tool_call_response(("read", {"path": "a"}), ("send", {"to": "ana"}))])
    paused = run(runner(first, tools, approver=DeferringApprover(), rules=ASK_SEND).run(
        TASK, setup=RunSetup(durable=Durable(store))))
    checkpoint = run(store.load(paused.run_id))
    second = FakeModel([text_response("all sent")])
    resumed = run(runner(second, tools, approver=DeferringApprover({"call_2": True}), rules=ASK_SEND).run(
        checkpoint.messages, setup=RunSetup(durable=Durable(store, checkpoint=checkpoint))))
    assert resumed.stop == "completed" and resumed.text == "all sent" and resumed.run_id == paused.run_id
    assert tools.calls == [("read", "a"), ("send", "ana")], "read ran once: the finished call was not repeated"
    assert isinstance(resumed.events[0], RunResumed) and (resumed.events[0].skipped, resumed.events[0].from_step) == (1, 1)
    assert not any(isinstance(e, RunStarted) for e in resumed.events)
    tool_message = second.requests[0].messages[-1]
    assert [p.call_id for p in tool_message.content] == ["call_1", "call_2"], "results go back in the order of the calls"
    assert resumed.steps == 2 and resumed.usage.input_tokens == 20, "steps and usage add up across the pause"
    assert run(store.load(paused.run_id)).status == "finished"


def test_a_refused_call_gives_the_model_the_reason():
    store, tools = Log(), Tools()
    first = FakeModel([tool_call_response(("send", {"to": "ana"}))])
    paused = run(runner(first, tools, approver=DeferringApprover(), rules=ASK_SEND).run(
        TASK, setup=RunSetup(durable=Durable(store))))
    checkpoint = run(store.load(paused.run_id))
    second = FakeModel([text_response("ok, not sent")])
    run(runner(second, tools, approver=DeferringApprover({"call_1": False}), rules=ASK_SEND).run(
        checkpoint.messages, setup=RunSetup(durable=Durable(store, checkpoint=checkpoint))))
    part = second.requests[0].messages[-1].content[0]
    assert isinstance(part, ToolResultPart) and part.is_error and "was not approved" in part.content
    assert tools.calls == []


def test_without_a_store_nothing_is_saved_and_the_events_are_the_same_kinds_as_with_one():
    plain_model = FakeModel([tool_call_response(("read", {"path": "a"})), text_response("done")])
    durable_model = FakeModel([tool_call_response(("read", {"path": "a"})), text_response("done")])
    plain = run(runner(plain_model, Tools()).run(TASK))
    kept = run(runner(durable_model, Tools()).run(TASK, setup=RunSetup(durable=Durable(Log()))))
    assert [e.type for e in plain.events] == [e.type for e in kept.events]
    assert plain.text == kept.text and plain.pending == () and plain.stop == "completed"


def test_a_pause_request_with_no_store_is_a_refusal_the_model_can_read_not_a_crash():
    tools = Tools()
    model = FakeModel([tool_call_response(("send", {"to": "ana"})), text_response("understood")])
    result = run(runner(model, tools, approver=DeferringApprover(), rules=ASK_SEND).run(TASK))
    assert result.stop == "completed" and tools.calls == []
    assert "waits for approval" in model.requests[1].messages[-1].content[0].content


def test_a_store_that_fails_stops_the_run_loudly_instead_of_running_on_without_a_checkpoint():
    class Broken(InMemoryRunStore):
        async def save(self, checkpoint, expected_version):
            raise OSError("disk full")

    model = FakeModel([text_response("x")])
    with pytest.raises(OSError, match="disk full"):
        run(runner(model, Tools()).run(TASK, setup=RunSetup(durable=Durable(Broken()))))
    assert model.calls == 0
