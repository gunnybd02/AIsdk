"""Approval: a tool call waits for an approver, then runs or is refused; it never waits forever."""
import asyncio

from aisdk.contract import PolicyConfig, PolicyRule
from aisdk.core import Agent, CancelToken, function_tool
from aisdk.core.approval import make_ask
from aisdk.core.policy import policy_middleware
from aisdk.ports.approval import ApprovalDecision, Approver
from aisdk.testkit import FakeModel, text_response, tool_call_response
from aisdk.testkit.approvers import HangingApprover, ScriptedApprover

ASK_SHELL = PolicyConfig(rules=(PolicyRule(tool="shell", action="ask", reason="changes the machine"),))


def build(approver, script, timeout_s=None, config=ASK_SHELL):
    runs = []

    @function_tool
    def shell(cmd: str) -> str:
        """Run a command."""
        runs.append(cmd)
        return f"ran {cmd}"

    model = FakeModel(script)
    agent = Agent(model="fake/x", providers=[model], tools=[shell],
                  tool_middleware=[policy_middleware(config, make_ask(approver, timeout_s))])
    return agent, model, runs


def kinds(result):
    return [e.type for e in result.events]


def test_the_tool_runs_only_after_the_approver_allows_it_and_the_events_tell_the_story_in_order():
    approver = ScriptedApprover([True])
    agent, model, runs = build(approver, [tool_call_response(("shell", {"cmd": "ls"})), text_response("done")])
    result = agent.run_sync("go")
    assert runs == ["ls"] and result.stop == "completed"
    assert isinstance(approver, Approver)
    request = approver.requests[0]
    assert (request.call_id, request.name, request.arguments, request.reason) == (
        "call_1", "shell", {"cmd": "ls"}, "changes the machine")
    story = [k for k in kinds(result) if k in {"policy_decided", "approval_requested", "approval_decided",
                                                "tool_returned"}]
    assert story == ["policy_decided", "approval_requested", "approval_decided", "tool_returned"]
    decided = next(e for e in result.events if e.type == "approval_decided")
    assert (decided.approved, decided.by) == (True, "scripted")


def test_a_refusal_keeps_the_tool_from_running_and_the_model_reads_the_reason():
    agent, model, runs = build(ScriptedApprover(["not on production"]),
                               [tool_call_response(("shell", {"cmd": "rm -rf /"})), text_response("understood")])
    result = agent.run_sync("go")
    assert runs == [] and result.text == "understood"
    part = model.requests[1].messages[2].content[0]
    assert part.is_error and "shell was not approved: not on production" in part.content
    decided = next(e for e in result.events if e.type == "approval_decided")
    assert decided.approved is False and decided.reason == "not on production"


def test_an_approver_can_answer_with_a_full_decision_naming_who_answered():
    answer = ApprovalDecision(approved=True, reason="checked", by="alice")
    agent, model, runs = build(ScriptedApprover([answer]), [tool_call_response(("shell", {"cmd": "ls"})), text_response("ok")])
    result = agent.run_sync("go")
    decided = next(e for e in result.events if e.type == "approval_decided")
    assert runs == ["ls"] and (decided.by, decided.reason) == ("alice", "checked")


def test_an_approver_that_breaks_is_a_refusal_never_an_approval():
    agent, model, runs = build(ScriptedApprover([RuntimeError("the chat is down")]),
                               [tool_call_response(("shell", {"cmd": "ls"})), text_response("ok")])
    assert agent.run_sync("go").stop == "completed"
    assert runs == []
    assert "the approver failed: RuntimeError: the chat is down" in model.requests[1].messages[2].content[0].content


def test_an_approver_that_does_not_answer_in_time_means_a_refusal_with_that_reason():
    approver = HangingApprover()
    agent, model, runs = build(approver, [tool_call_response(("shell", {"cmd": "ls"})), text_response("ok")],
                               timeout_s=0.05)
    result = agent.run_sync("go")
    assert runs == []
    decided = next(e for e in result.events if e.type == "approval_decided")
    assert (decided.approved, decided.by) == (False, "timeout")
    assert "no answer within 0.05 seconds" in model.requests[1].messages[2].content[0].content


def test_cancelling_while_waiting_for_a_person_stops_the_run_and_still_writes_the_decision():
    async def main():
        waiting = asyncio.Event()
        approver = HangingApprover(on_wait=waiting.set)
        agent, model, runs = build(approver, [tool_call_response(("shell", {"cmd": "ls"})), text_response("never")])
        token = CancelToken()
        task = asyncio.ensure_future(agent.run("go", cancel=token))
        await waiting.wait()
        token.cancel()
        return await asyncio.wait_for(task, timeout=2), model, runs

    result, model, runs = asyncio.run(main())
    assert result.stop == "cancelled" and runs == [] and model.calls == 1
    decided = next(e for e in result.events if e.type == "approval_decided")
    assert (decided.approved, decided.by) == (False, "cancel")
    assert kinds(result)[-1] == "run_finished"


def test_other_calls_of_the_same_turn_are_not_held_up_by_a_call_waiting_for_approval():
    async def main():
        approver = HangingApprover()
        runs = []

        @function_tool
        def shell(cmd: str) -> str:
            """Run."""
            runs.append(cmd)
            return "ok"

        @function_tool
        async def read(path: str) -> str:
            """Read."""
            runs.append(path)
            asyncio.get_running_loop().call_later(0.05, approver.release)
            return "text"

        model = FakeModel([tool_call_response(("shell", {"cmd": "ls"}), ("read", {"path": "a"})), text_response("ok")])
        agent = Agent(model="fake/x", providers=[model], tools=[shell, read],
                      tool_middleware=[policy_middleware(ASK_SHELL, make_ask(approver, 2))])
        return await agent.run("go"), runs

    result, runs = asyncio.run(main())
    assert runs == ["a", "ls"], "read ran while shell waited, then shell ran once approved"
    assert result.stop == "completed"
