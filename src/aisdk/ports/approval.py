"""The approver port: whoever answers "may this tool call run?". A person at a terminal, a chat, a web page, a test."""
from typing import Any, Protocol, runtime_checkable

from pydantic import Field

from aisdk.contract.messages import Frozen


class ApprovalRequest(Frozen):
    """What the approver is shown: which tool, with which arguments, and why a person is asked."""

    call_id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


class ApprovalDecision(Frozen):
    """The answer. ``reason`` is shown to the model when the call is refused. ``by`` names who answered."""

    approved: bool
    reason: str = ""
    by: str = ""


@runtime_checkable
class Approver(Protocol):
    """Decides a request. It may take as long as it needs: the caller sets the time limit and handles a cancel."""

    async def ask(self, request: ApprovalRequest) -> ApprovalDecision:
        """Return the decision. Raising counts as a refusal."""
        ...
