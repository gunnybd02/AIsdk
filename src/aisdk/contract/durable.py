"""What a durable run keeps between processes: its checkpoint, and the approvals it is waiting for.

A checkpoint is written after every model answer and every tool result. It holds the whole of what the loop knows plus a
journal of the tool calls of the batch in progress, so a new process can carry on without repeating what was done.
"""
from typing import Literal, Optional

from pydantic import Field

from aisdk.contract.messages import Frozen, Message, ToolCallPart, ToolResultPart
from aisdk.contract.usage import Usage

RunStatus = Literal["running", "paused", "finished"]


class PendingApproval(Frozen):
    """A tool call that waits for a person: the call as the model made it, and why it was held."""

    call: ToolCallPart
    reason: str = ""


class RunCheckpoint(Frozen):
    """The saved state of one run.

    ``done_results`` holds the results already returned for the tool calls of the last assistant message, by call id.
    ``started`` names the calls that began and have no result yet: after a crash, those are the calls whose effect is
    unknown. ``pending`` is what a ``paused`` run waits for. ``elapsed_s`` is the time the run has used so far, so a time
    budget keeps counting across processes. ``version`` goes up by one on each save.
    """

    run_id: str
    version: int = Field(ge=1)
    status: RunStatus
    messages: tuple[Message, ...]
    usage: Usage = Field(default_factory=Usage.zero)
    steps: int = Field(default=0, ge=0)
    elapsed_s: float = Field(default=0.0, ge=0)
    done_results: dict[str, ToolResultPart] = Field(default_factory=dict)
    started: tuple[str, ...] = ()
    pending: tuple[PendingApproval, ...] = ()
    task: str = ""
    session_id: Optional[str] = None
    stop: Optional[str] = None  # how a finished run ended
    text: str = ""
    error: Optional[str] = None
    updated_at: float = 0.0
