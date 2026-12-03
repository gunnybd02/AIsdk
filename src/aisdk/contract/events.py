"""Events: the one stream every step of a run is written to.

Traces, a UI, a replay and cost numbers all read this stream; nothing has a path of its own. The runner stamps ``seq``
(increasing from 1), ``ts`` and ``run_id``; code that creates an event elsewhere (a middleware) leaves them at their
defaults and the runner fills them in.
"""
from typing import Annotated, Any, Literal, Optional, TypeVar, Union

from pydantic import Field, TypeAdapter

from aisdk.contract.durable import PendingApproval
from aisdk.contract.messages import Frozen, Message
from aisdk.contract.model import StopReason
from aisdk.contract.usage import Usage

_T = TypeVar("_T")

RunStop = Literal["completed", "budget", "cancelled", "error"]
# RunStop, a run waiting for a person, and a run whose last answer was cut at ``max_tokens``.
ResultStop = Literal["completed", "budget", "cancelled", "error", "paused", "truncated", "invalid_output"]
BudgetKind = Literal["steps", "tokens", "seconds", "usd"]


class EventBase(Frozen):
    """Fields every event has."""

    seq: int = 0
    ts: float = 0.0
    run_id: str = ""


class RunStarted(EventBase):
    """A run began."""

    type: Literal["run_started"] = "run_started"
    task: str = ""


class ModelRequested(EventBase):
    """A model call is about to be made."""

    type: Literal["model_requested"] = "model_requested"
    step: int
    model: str


class TextDelta(EventBase):
    """A piece of text of an answer being streamed."""

    type: Literal["text_delta"] = "text_delta"
    text: str


class ToolCallDelta(EventBase):
    """A piece of a tool call being streamed."""

    type: Literal["tool_call_delta"] = "tool_call_delta"
    index: int
    call_id: Optional[str] = None
    name: Optional[str] = None
    arguments_delta: str = ""


class ModelResponded(EventBase):
    """A model call returned. ``model`` is the model that really answered, after any fallback."""

    type: Literal["model_responded"] = "model_responded"
    step: int
    model: str
    stop_reason: StopReason
    usage: Usage


class ServedByChanged(EventBase):
    """The host that answered is not the one that answered before (OpenRouter routes a model between hosts). A prompt cache
    lives on one host, so this call most likely paid full price for what the cache held. ``step`` is the model call that moved."""

    type: Literal["served_by_changed"] = "served_by_changed"
    step: int
    before: str
    after: str


class OutputRejected(EventBase):
    """The final answer did not fit the output schema and went back to the model to fix. ``source`` is where it came from: the
    output tool's input, or the text of the answer; ``attempt`` counts the rejections so far."""

    type: Literal["output_rejected"] = "output_rejected"
    step: int
    attempt: int
    source: Literal["tool", "text"]
    errors: tuple[str, ...]


class SubagentStarted(EventBase):
    """A child agent began the work the parent gave it through the tool call ``call_id``. ``depth`` is 1 for a child of the
    top agent. ``task`` is the start of the task it was given."""

    type: Literal["subagent_started"] = "subagent_started"
    call_id: str
    name: str
    model: str
    depth: int = 1
    task: str = ""


class SubagentFinished(EventBase):
    """A child agent ended. ``usage`` is everything it spent, which the parent's usage and budget count too."""

    type: Literal["subagent_finished"] = "subagent_finished"
    call_id: str
    name: str
    stop: str
    steps: int
    usage: Usage
    seconds: float = 0.0
    error: Optional[str] = None


class OutputAccepted(EventBase):
    """The final answer fits the output schema; ``rejected`` is how many answers before it did not."""

    type: Literal["output_accepted"] = "output_accepted"
    step: int
    source: Literal["tool", "text"]
    rejected: int = 0


class AnswerTruncated(EventBase):
    """An answer stopped at ``max_tokens``, so it may end in the middle. ``step`` is the model call that was cut and
    ``continuing`` says whether the agent asks the model to go on."""

    type: Literal["answer_truncated"] = "answer_truncated"
    step: int
    output_tokens: int
    continuing: bool


class Retrying(EventBase):
    """A model call failed and will be tried again."""

    type: Literal["retrying"] = "retrying"
    attempt: int
    delay_s: float
    error: str


class ModelFallback(EventBase):
    """A model gave up and the next model of the chain takes over."""

    type: Literal["model_fallback"] = "model_fallback"
    from_model: str
    to_model: str
    reason: str


class ToolRequested(EventBase):
    """The model asked for a tool and it is about to run."""

    type: Literal["tool_requested"] = "tool_requested"
    call_id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolReturned(EventBase):
    """A tool finished, with a result or an error."""

    type: Literal["tool_returned"] = "tool_returned"
    call_id: str
    name: str
    is_error: bool
    duration_s: float = 0.0


PolicyAction = Literal["allow", "deny", "ask"]


class PolicyDecided(EventBase):
    """The policy ruled on a tool call. ``rule`` names the rule that matched (None when the default applied)."""

    type: Literal["policy_decided"] = "policy_decided"
    call_id: str
    name: str
    action: PolicyAction
    rule: Optional[str] = None
    reason: str = ""


class ApprovalRequested(EventBase):
    """A tool call waits for a person (or another approver) to allow or refuse it."""

    type: Literal["approval_requested"] = "approval_requested"
    call_id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


class ApprovalDecided(EventBase):
    """The answer to an approval request. A timeout or a cancel is an answer of ``approved=False``."""

    type: Literal["approval_decided"] = "approval_decided"
    call_id: str
    name: str
    approved: bool
    reason: str = ""
    by: str = ""


class SessionLoaded(EventBase):
    """The run carries on a saved conversation. ``repaired`` counts the tool calls that had no result and were closed."""

    type: Literal["session_loaded"] = "session_loaded"
    session_id: str
    messages: int
    repaired: int = 0


class ContextCompacted(EventBase):
    """The messages sent to the model were shortened. Token counts are estimates. The saved conversation is not changed."""

    type: Literal["context_compacted"] = "context_compacted"
    strategy: str
    dropped_messages: int
    tokens_before: int
    tokens_after: int
    summary_tokens: int = 0


class MemoryRecalled(EventBase):
    """These remembered items were put in the system prompt for this run."""

    type: Literal["memory_recalled"] = "memory_recalled"
    ids: tuple[str, ...]


class RunResumed(EventBase):
    """A durable run carries on from its checkpoint. ``skipped`` tool calls already had a result and were not run again;
    ``rerun`` were run again; ``failed`` had begun with no result and were closed with an error instead of being repeated."""

    type: Literal["run_resumed"] = "run_resumed"
    from_step: int
    skipped: int = 0
    rerun: int = 0
    failed: int = 0


class RunPaused(EventBase):
    """The run stopped to wait for a person. ``call_ids`` are the tool calls that need an answer; resume with decisions."""

    type: Literal["run_paused"] = "run_paused"
    call_ids: tuple[str, ...]


class BudgetExceeded(EventBase):
    """A cap of the budget was reached. ``used`` is None when the cap cannot be checked (cost with no price)."""

    type: Literal["budget_exceeded"] = "budget_exceeded"
    kind: BudgetKind
    limit: float
    used: Optional[float] = None


class RunFinished(EventBase):
    """The run ended, and why."""

    type: Literal["run_finished"] = "run_finished"
    stop: RunStop
    text: str = ""
    usage: Usage = Field(default_factory=Usage)
    error: Optional[str] = None


Event = Annotated[
    Union[
        RunStarted, ModelRequested, TextDelta, ToolCallDelta, ModelResponded, AnswerTruncated, ServedByChanged, Retrying,
        ModelFallback, ToolRequested, ToolReturned, BudgetExceeded, RunFinished, PolicyDecided, ApprovalRequested, ApprovalDecided,
        SessionLoaded, ContextCompacted, MemoryRecalled, RunResumed, RunPaused, OutputRejected, OutputAccepted,
        SubagentStarted, SubagentFinished,
    ],
    Field(discriminator="type"),
]


class RunResult(Frozen):
    """The outcome of a run: the final text, why it stopped, what it used, and the whole record."""

    run_id: str
    stop: ResultStop
    text: str
    usage: Usage
    steps: int
    messages: tuple[Message, ...]
    events: tuple[Event, ...]
    error: Optional[str] = None
    session_id: Optional[str] = None
    session_version: Optional[int] = None  # the version saved at the end of the run
    pending: tuple[PendingApproval, ...] = ()  # when stop is "paused": the calls waiting for a person
    output: Optional[Any] = None  # with an output schema: the final answer as data, checked against it (None otherwise)

    def output_as(self, kind: type[_T]) -> _T:
        """The output as ``kind`` (a pydantic model or any type pydantic reads). Raises when the run has no output."""
        if self.output is None:
            raise ValueError(f"the run has no output (stop={self.stop!r})")
        return TypeAdapter(kind).validate_python(self.output)
