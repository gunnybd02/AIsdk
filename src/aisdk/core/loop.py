"""The loop of an agent, as a pure function.

``step(state, input, budget=...)`` returns the new state and what to do next. It calls no model, runs no tool, reads
no clock and writes nothing: the runner does those things and feeds the results back in. That keeps the loop small,
easy to test, and the same whether a run is live, replayed or resumed.

At most one effect comes back from a step: call the model, run tools, or finish.

With an output spec (``output=``), the final answer must fit a schema. In ``tool`` mode the model gives it by calling the output
tool; a call that fits ends the run, one that does not gets the errors back as the tool's result. In the text modes the answer's
text must hold JSON that fits. A wrong answer goes back to the model to fix, at most ``max_retries`` times; after that the run
ends with ``invalid_output``. An effect then carries an ``OutputNote`` for the runner to publish.
"""
import json
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Optional, Union

from aisdk.contract.config import Budget
from aisdk.contract.events import RunStop
from aisdk.contract.messages import Message, TextPart, ToolCallPart, ToolResultPart
from aisdk.contract.model import ModelResponse
from aisdk.contract.usage import Usage
from aisdk.core.budget import BudgetHit, check_budget
from aisdk.core.output import OutputSpec, extract_json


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
    rejected: int = 0  # final answers that did not fit the output schema so far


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
    """The tools finished: one result per call, in the order of the calls. ``usage`` is what tools spent on model calls of
    their own (child agents): it counts in the run's usage and budget."""

    results: tuple[ToolResultPart, ...]
    now: float
    usage: Usage = field(default_factory=Usage.zero)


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
class OutputNote:
    """What happened to a final answer checked against the output schema: the runner turns it into an event."""

    accepted: bool
    step: int
    source: Literal["tool", "text"]
    rejected: int  # how many answers did not fit, this one included when it did not
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class CallModel:
    """Call the model with the messages of the state; this is model call number ``step``. ``tool_choice`` asks the model to
    call that tool (the output tool, after a final answer given as text)."""

    step: int
    tool_choice: Optional[str] = None
    note: Optional[OutputNote] = None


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
    output: Any = None  # the final answer as data, when it fit the output schema
    invalid_output: bool = False  # the final answer never fit: the run ends as ``error`` and the result says ``invalid_output``
    note: Optional[OutputNote] = None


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


FINAL_GIVEN = "Received: this is the final answer."
NOT_RUN = "Not run: the final answer was given in the same reply."


def _accept(state: RunState, value: Any, source: Literal["tool", "text"], text: str) -> tuple[RunState, list[Effect]]:
    note = OutputNote(accepted=True, step=state.steps, source=source, rejected=state.rejected)
    shown = text or json.dumps(value, ensure_ascii=False)
    return replace(state, done=True), [Finish(stop="completed", text=shown, output=value, note=note)]


def _reject(state: RunState, errors: list[str], source: Literal["tool", "text"], now: float, budget: Budget, output: OutputSpec,
            text: str, tool_choice: Optional[str]) -> tuple[RunState, list[Effect]]:
    rejected = replace(state, rejected=state.rejected + 1)
    note = OutputNote(accepted=False, step=state.steps, source=source, rejected=rejected.rejected, errors=tuple(errors))
    if rejected.rejected > output.max_retries:
        error = (f"the final answer did not fit the output schema after {rejected.rejected} tries: " + "; ".join(errors[:3]))
        return replace(rejected, done=True), [Finish(stop="error", text=text, error=error, invalid_output=True, note=note)]
    hit = check_budget(budget, steps=rejected.steps, usage=rejected.usage, elapsed=now - state.started_at)
    if hit is not None:
        return replace(rejected, done=True), [Finish(stop="budget", text=text, hit=hit, note=note)]
    return rejected, [CallModel(step=rejected.steps + 1, tool_choice=tool_choice, note=note)]


def _answered_with_output(answered: RunState, response: ModelResponse, text: str, now: float, budget: Budget,
                          output: OutputSpec) -> tuple[RunState, list[Effect]]:
    """A whole answer (not cut) of a run that must end with data fitting the output schema."""
    calls = response.tool_calls
    given = next((c for c in calls if c.name == output.name), None) if output.mode == "tool" else None
    if given is not None:
        value, errors = output.check(output.from_tool(given.arguments))
        results = tuple(
            ToolResultPart(call_id=c.id, content=(FINAL_GIVEN if not errors else output.tool_errors(errors)), is_error=bool(errors))
            if c is given else ToolResultPart(call_id=c.id, content=NOT_RUN, is_error=True) for c in calls)
        closed = replace(answered, messages=answered.messages + (Message(role="user", content=results),))
        if not errors:
            return _accept(closed, value, "tool", text)
        return _reject(closed, errors, "tool", now, budget, output, text, tool_choice=output.name)
    if calls:  # other tools first: run them as usual
        hit = check_budget(budget, steps=answered.steps, usage=answered.usage, elapsed=now - answered.started_at)
        if hit is not None:
            return _finish(answered, "budget", hit=hit, text=response.text)
        return answered, [RunTools(calls=calls)]
    found, why = extract_json(text)
    value, errors = (None, [why]) if why else output.check(found)
    if not errors:  # in tool mode too: JSON that fits, written as text, is taken rather than asked for again
        return _accept(answered, value, "text", text)
    if output.mode == "tool":
        errors = [f"the final answer was text, not a call to {output.name}", *([] if why else errors)]
        asked = replace(answered, messages=answered.messages + (Message.user(output.call_the_tool()),))
        return _reject(asked, errors, "text", now, budget, output, text, tool_choice=output.name)
    asked = replace(answered, messages=answered.messages + (Message.user(output.text_errors(errors)),))
    return _reject(asked, errors, "text", now, budget, output, text, tool_choice=None)


def step(state: RunState, event_in: Input, *, budget: Budget, on_max_tokens: Literal["stop", "continue"] = "stop",
         max_continuations: int = 2, output: Optional[OutputSpec] = None) -> tuple[RunState, list[Effect]]:
    """One turn of the loop.

    Args:
        state: what the run knows now.
        event_in: what just happened.
        budget: the caps of the run.
        on_max_tokens: ``stop`` ends a run whose answer was cut at ``max_tokens``, ``continue`` asks the model to go on.
        max_continuations: how many times in a row the model is asked to go on.
        output: the shape the final answer must fit, and how to ask for it (see ``aisdk.core.output``).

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
        if output is not None:
            text = "".join(state.chain) + response.text
            return _answered_with_output(replace(answered, continuations=0, chain=()), response, text, event_in.now, budget,
                                         output)
        if not response.tool_calls:  # the answer is final: the whole chain of cut answers and this one are the text
            return _finish(answered, "completed", text="".join(state.chain) + response.text)
        answered = replace(answered, continuations=0, chain=())  # an answer that is not cut ends the chain
        hit = check_budget(budget, steps=answered.steps, usage=answered.usage, elapsed=event_in.now - state.started_at)
        if hit is not None:
            return _finish(answered, "budget", hit=hit, text=response.text)
        return answered, [RunTools(calls=response.tool_calls)]
    if isinstance(event_in, ToolsReturned):
        with_results = replace(state, messages=state.messages + (Message(role="user", content=event_in.results),),
                               usage=state.usage.plus(event_in.usage))
        return _go_on(with_results, event_in.now, budget)
    raise TypeError(f"the loop does not know what to do with {event_in!r}")
