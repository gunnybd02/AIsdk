"""Pausing a run to wait for a person, instead of waiting inside the process.

``DeferringApprover`` is the approver of a durable run. For a call whose answer is already known (given when the run is
resumed) it answers at once. For any other call it raises ``PauseRequested``: the policy middleware lets that pass, the
runner finishes the other calls of the batch, saves the run as ``paused`` and stops. The process can then end. When a person
has decided, ``Agent.resume`` runs the call again with the decision in hand.
"""
from typing import Mapping, Union

from aisdk.ports.approval import ApprovalDecision, ApprovalRequest

Decision = Union[bool, ApprovalDecision]


class PauseRequested(Exception):
    """A tool call needs a person's answer that is not available now. Not an error: the run is put aside."""

    def __init__(self, call_id: str, reason: str = "") -> None:
        super().__init__(f"the call {call_id} waits for approval" + (f": {reason}" if reason else ""))
        self.call_id = call_id
        self.reason = reason


class DeferringApprover:
    """Answers from decisions made earlier, and pauses the run for the calls it has no decision for."""

    def __init__(self, decisions: Mapping[str, Decision] = {}) -> None:  # noqa: B006 - never modified
        self._decisions = dict(decisions)

    async def ask(self, request: ApprovalRequest) -> ApprovalDecision:
        decision = self._decisions.get(request.call_id)
        if decision is None:
            raise PauseRequested(request.call_id, request.reason)
        if isinstance(decision, ApprovalDecision):
            return decision
        return ApprovalDecision(approved=bool(decision), by="resume",
                                reason="" if decision else "refused when the run was resumed")
