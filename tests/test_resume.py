"""Working out what a resumed run does next, and the approver that pauses a run instead of waiting."""
import asyncio

import pytest

from aisdk.contract import Message, ToolCallPart, ToolResultPart
from aisdk.core.pause import DeferringApprover, PauseRequested
from aisdk.core.resume import UNFINISHED, plan_resume
from aisdk.ports.approval import ApprovalDecision, ApprovalRequest


def run(coro):
    return asyncio.run(coro)


def call(i):
    return ToolCallPart(id=f"c{i}", name="t", arguments={"i": i})


def result(i, text="ok"):
    return ToolResultPart(call_id=f"c{i}", content=text)


BATCH = [Message.user("go"), Message(role="assistant", content=(call(1), call(2), call(3)))]


def test_a_task_or_a_message_of_results_at_the_end_means_call_the_model():
    assert plan_resume([], {}, ()).kind == "model"
    assert plan_resume([Message.user("go")], {}, ()).kind == "model"
    tools = BATCH + [Message(role="user", content=(result(1), result(2), result(3)))]
    assert plan_resume(tools, {}, ()).kind == "model"


def test_a_final_answer_at_the_end_means_the_run_was_already_over():
    assert plan_resume([Message.user("go"), Message.assistant("done")], {}, ()).kind == "finished"


@pytest.mark.parametrize("done_ids", [(), (1,), (2,), (1, 2), (1, 3), (1, 2, 3)])
def test_calls_with_a_result_are_never_run_again_whichever_ones_they_are(done_ids):
    done = {f"c{i}": result(i) for i in done_ids}
    plan = plan_resume(BATCH, done, started=[])
    assert plan.kind == "tools"
    assert [c.id for c in plan.to_run] == [f"c{i}" for i in (1, 2, 3) if i not in done_ids]
    assert plan.skipped == len(done_ids) and set(plan.known) == set(done) and [c.id for c in plan.calls] == ["c1", "c2", "c3"]


def test_a_call_that_began_with_no_result_is_closed_with_an_error_and_not_repeated_by_default():
    plan = plan_resume(BATCH, {"c1": result(1)}, started=["c2", "c3"])
    assert plan.to_run == () and plan.failed == 2 and plan.skipped == 1
    assert plan.known["c2"].is_error and plan.known["c2"].content == UNFINISHED and plan.known["c2"].call_id == "c2"
    assert plan.rerun == 0


def test_with_rerun_a_call_that_began_runs_again_and_a_call_not_begun_runs_too():
    plan = plan_resume(BATCH, {"c1": result(1)}, started=["c2"], unfinished="rerun")
    assert [c.id for c in plan.to_run] == ["c2", "c3"] and plan.rerun == 1 and plan.failed == 0


def test_a_done_call_wins_over_a_started_mark():
    plan = plan_resume(BATCH, {"c1": result(1)}, started=["c1"])
    assert plan.skipped == 1 and plan.failed == 0 and "c1" in plan.known and not plan.known["c1"].is_error


def test_the_plan_does_not_change_its_inputs():
    done = {"c1": result(1)}
    started = ["c2"]
    messages = list(BATCH)
    plan_resume(messages, done, started)
    assert done == {"c1": result(1)} and started == ["c2"] and messages == BATCH


# --- the approver that pauses -----------------------------------------------------------------------------------------
def request(i=1):
    return ApprovalRequest(call_id=f"c{i}", name="send", arguments={"to": "a"}, reason="sends mail")


def test_a_call_with_no_decision_pauses_the_run_and_says_which_call_and_why():
    with pytest.raises(PauseRequested, match="c1") as caught:
        run(DeferringApprover().ask(request()))
    assert caught.value.call_id == "c1" and caught.value.reason == "sends mail"


def test_a_decision_given_earlier_is_used_for_that_call_only():
    approver = DeferringApprover({"c1": True, "c2": False})
    yes, no = run(approver.ask(request(1))), run(approver.ask(request(2)))
    assert yes.approved and yes.by == "resume" and not no.approved and "refused" in no.reason
    with pytest.raises(PauseRequested):
        run(approver.ask(request(3)))


def test_a_full_decision_keeps_its_reason_and_the_approver_does_not_share_state_between_instances():
    full = ApprovalDecision(approved=False, reason="not on Fridays", by="ana")
    assert run(DeferringApprover({"c1": full}).ask(request())) == full
    with pytest.raises(PauseRequested):
        run(DeferringApprover().ask(request()))
