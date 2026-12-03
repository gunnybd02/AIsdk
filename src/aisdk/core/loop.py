"""The loop of an agent, as a pure function.

``step(state, input, budget=...)`` returns the new state and what to do next. It calls no model, runs no tool, reads
no clock and writes nothing: the runner does those things and feeds the results back in. That keeps the loop small,
easy to test, and the same whether a run is live, replayed or resumed.

At most one effect comes back from a step: call the model, run tools, or finish.
"""
from dataclasses import dataclass, field, replace
from typing import Literal, Optional, Union

from aisdk.contract.config import Budget
from aisdk.contract.events import RunStop
from aisdk.contract.messages import Message, TextPart, ToolCallPart, ToolResultPart
from aisdk.contract.model import ModelResponse
from aisdk.contract.usage import Usage
from aisdk.core.budget import BudgetHit, check_budget


@dataclass(frozen=True)
class RunState:
    """Everything the loop knows about a run."""

    messages: tuple[Message, ...] = ()
    usage: Usage = field(default_factory=Usage.zero)
    steps: int = 0  # model calls answered so far
    started_at: float = 0.0
    done: bool = False
    continuations: int = 0  # answers cut at max_tokens in a row that the agent asked to continue
    chain: tuple[str, ...] = ()  # the texts of the cut answers of the chain in progress, in order


# --- what goes in --------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Start:
    """The run begins with these messages."""

    task: tuple[Message, ...]
    now: float


@dataclass(frozen=True)
class ModelReturned:
    """The model answered."""

    response: ModelResponse
    now: float


@dataclass(frozen=True)
class ToolsReturned:
    """The tools finished: one result per call, in the order of the calls."""

    results: tuple[ToolResultPart, ...]
    now: float


@dataclass(frozen=True)
class Cancelled:
    """The caller cancelled the run."""


@dataclass(frozen=True)
class Failed:
    """A model call (or something around it) failed for good."""

    error: str


Input = Union[Start, ModelReturned, ToolsReturned, Cancelled, Failed]


# --- what comes out ------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class CallModel:
    """Call the model with the messages of the state; this is model call number ``step``."""

    step: int


@dataclass(frozen=True)
class RunTools:
    """Run these tool calls, all at once."""

    calls: tuple[ToolCallPart, ...]


@dataclass(frozen=True)
class Finish:
    """The run is over. ``truncated`` says the last answer was cut at ``max_tokens``: the run then ends as ``completed``
    with ``RunResult.stop == "truncated"``."""

    stop: RunStop
    text: str = ""
    hit: Optional[BudgetHit] = None
    error: Optional[str] = None
    truncated: bool = False


Effect = Union[CallModel, RunTools, Finish]


def _last_assistant_text(messages: tuple[Message, ...]) -> str:
    for message in reversed(messages):
        if message.role == "assistant" and message.text:
            return message.text
    return ""


def _finish(state: RunState, stop: RunStop, *, hit: Optional[BudgetHit] = None, error: Optional[str] = None,
            text: Optional[str] = None, truncated: bool = False) -> tuple[RunState, list[Effect]]:
    final = text if text is not None else _last_assistant_text(state.messages)
    return replace(state, done=True), [Finish(stop=stop, text=final, hit=hit, error=error, truncated=truncated)]


def _go_on(state: RunState, now: float, budget: Budget) -> tuple[RunState, list[Effect]]:
    """Call the model again, unless a cap says the run has gone far enough."""
    hit = check_budget(budget, steps=state.steps, usage=state.usage, elapsed=now - state.started_at)
    if hit is not None:
        return _finish(state, "budget", hit=hit)
    return state, [CallModel(step=state.steps + 1)]


# What the agent says to the model when an answer was cut at ``max_tokens`` and it asks it to go on.
CONTINUE_PROMPT = "Continue exactly where you stopped. Do not repeat anything you already wrote."


def _cut(state: RunState, response: ModelResponse, now: float, budget: Budget, *,
         on_max_tokens: Literal["stop", "continue"], max_continuations: int) -> tuple[RunState, list[Effect]]:
    """The answer stopped at ``max_tokens``: end the run, or ask the model to go on from where it stopped."""
    chain = state.chain + (response.text,)
    cut = replace(state, chain=chain)
    if on_max_tokens == "continue" and state.continuations < max_continuations:
        hit = check_budget(budget, steps=cut.steps, usage=cut.usage, elapsed=now - state.started_at)
        if hit is not None:  # the continuation would be one model call too many
            return _finish(cut, "budget", hit=hit, text="".join(chain))
        asked = replace(cut, continuations=state.continuations + 1,
                        messages=cut.messages + (Message.user(CONTINUE_PROMPT),))
        return asked, [CallModel(step=asked.steps + 1)]
    return _finish(cut, "completed", text="".join(chain), truncated=True)


def step(state: RunState, event_in: Input, *, budget: Budget, on_max_tokens: Literal["stop", "continue"] = "stop",
         max_continuations: int = 2) -> tuple[RunState, list[Effect]]:
    """One turn of the loop.

    Args:
        state: what the run knows now.
        event_in: what just happened.
        budget: the caps of the run.
        on_max_tokens: ``stop`` ends a run whose answer was cut at ``max_tokens``, ``continue`` asks the model to go on.
        max_continuations: how many times in a row the model is asked to go on.

    Returns:
        The new state, and a list with the one thing to do next (empty once the run is done).
    """
    if state.done:
        return state, []
    if isinstance(event_in, Cancelled):
        return _finish(state, "cancelled")
    if isinstance(event_in, Failed):
        return _finish(state, "error", error=event_in.error)
    if isinstance(event_in, Start):
        started = replace(state, messages=state.messages + event_in.task, started_at=event_in.now)
        return _go_on(started, event_in.now, budget)
    if isinstance(event_in, ModelReturned):
        response = event_in.response
        cut = response.stop_reason == "max_tokens"
        content = response.content
        if cut:  # a half-written tool call must not run: drop it and keep the text of the answer
            content = tuple(part for part in content if not isinstance(part, ToolCallPart)) or (TextPart(text=""),)
        answered = replace(
            state,
            messages=state.messages + (Message(role="assistant", content=content, extra=dict(response.extra)),),
            usage=state.usage.plus(response.usage),
            steps=state.steps + 1,
        )
        if cut:
            return _cut(answered, response, event_in.now, budget, on_max_tokens=on_max_tokens,
                        max_continuations=max_continuations)
        if not response.tool_calls:  # the answer is final: the whole chain of cut answers and this one are the text
            return _finish(answered, "completed", text="".join(state.chain) + response.text)
        answered = replace(answered, continuations=0, chain=())  # an answer that is not cut ends the chain
        hit = check_budget(budget, steps=answered.steps, usage=answered.usage, elapsed=event_in.now - state.started_at)
        if hit is not None:
            return _finish(answered, "budget", hit=hit, text=response.text)
        return answered, [RunTools(calls=response.tool_calls)]
    if isinstance(event_in, ToolsReturned):
        with_results = replace(state, messages=state.messages + (Message(role="user", content=event_in.results),))
        return _go_on(with_results, event_in.now, budget)
    raise TypeError(f"the loop does not know what to do with {event_in!r}")
