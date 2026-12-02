"""Asking an approver on behalf of the policy: the ``ask`` function that ``policy_middleware`` takes.

While the approver thinks, the tool call waits and the run is paused at that call. The wait ends with an answer, with the
time limit (a refusal), with an error of the approver (a refusal), or with a cancel of the run, which stops the wait and
still writes the decision to the event stream, so the record is whole. An approver that raises ``PauseRequested`` (see
``core.pause``) puts the run aside instead: the exception goes on up, and no decision is written.
"""
import asyncio
from typing import Optional

from aisdk.contract.events import ApprovalDecided, ApprovalRequested
from aisdk.contract.messages import ToolCallPart
from aisdk.core.pause import PauseRequested
from aisdk.core.pipeline import emit
from aisdk.core.policy import Ask
from aisdk.ports.approval import ApprovalDecision, ApprovalRequest, Approver


def make_ask(approver: Approver, timeout_s: Optional[float] = None) -> Ask:
    """The ``ask`` function for ``policy_middleware``: it asks ``approver`` and gives up after ``timeout_s`` seconds."""

    async def ask(call: ToolCallPart, reason: str) -> tuple[bool, str]:
        emit(ApprovalRequested(call_id=call.id, name=call.name, arguments=dict(call.arguments), reason=reason))
        request = ApprovalRequest(call_id=call.id, name=call.name, arguments=dict(call.arguments), reason=reason)
        try:
            decision = await asyncio.wait_for(approver.ask(request), timeout_s)
        except asyncio.TimeoutError:
            decision = ApprovalDecision(approved=False, reason=f"no answer within {timeout_s:g} seconds", by="timeout")
        except asyncio.CancelledError:
            _decided(call, ApprovalDecision(approved=False, reason="the run was cancelled", by="cancel"))
            raise
        except PauseRequested:  # the run is put aside to wait for a person: not an answer, and not a failure
            raise
        except Exception as e:  # an approver that breaks must never become "yes"
            decision = ApprovalDecision(approved=False, reason=f"the approver failed: {type(e).__name__}: {e}",
                                        by="error")
        _decided(call, decision)
        return decision.approved, decision.reason

    return ask


def _decided(call: ToolCallPart, decision: ApprovalDecision) -> None:
    emit(ApprovalDecided(call_id=call.id, name=call.name, approved=decision.approved, reason=decision.reason,
                         by=decision.by))
