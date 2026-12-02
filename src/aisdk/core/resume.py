"""What a resumed run does next, worked out from its saved messages and its journal of tool results. Pure: no I/O.

A run saved in the middle of a batch of tool calls has some results and not others. Three kinds of call can be found:

* **done**: its result is in the journal. It is never run again.
* **begun, no result** (the process died while it ran): nobody knows whether it had an effect. With ``fail`` it is closed with
  an error the model can read and is NOT repeated; with ``rerun`` it runs again.
* **not begun** (or waiting for approval): it runs now.
"""
from dataclasses import dataclass
from typing import Literal, Mapping, Sequence

from aisdk.contract.messages import Message, ToolCallPart, ToolResultPart

UNFINISHED = ("this tool had started when the run was interrupted and left no result, so it may or may not have taken "
              "effect; it was not run again")


@dataclass(frozen=True)
class ResumePlan:
    """The next thing to do: ``model`` (call the model), ``tools`` (run ``to_run``, then use ``known`` for the rest) or
    ``finished`` (the last answer was final). ``known`` holds the results already in hand, by call id."""

    kind: Literal["model", "tools", "finished"]
    to_run: tuple[ToolCallPart, ...] = ()
    known: Mapping[str, ToolResultPart] = None  # type: ignore[assignment]
    calls: tuple[ToolCallPart, ...] = ()  # every call of the batch, in the order the results must go back
    skipped: int = 0
    rerun: int = 0
    failed: int = 0

    def __post_init__(self) -> None:
        if self.known is None:
            object.__setattr__(self, "known", {})


def plan_resume(messages: Sequence[Message], done: Mapping[str, ToolResultPart], started: Sequence[str],
                unfinished: Literal["fail", "rerun"] = "fail") -> ResumePlan:
    """Work out what a run saved with these messages and this journal does next."""
    if not messages:
        return ResumePlan(kind="model")
    last = messages[-1]
    if last.role != "assistant":
        return ResumePlan(kind="model")
    calls = last.tool_calls
    if not calls:
        return ResumePlan(kind="finished")
    known: dict[str, ToolResultPart] = {}
    to_run: list[ToolCallPart] = []
    skipped = rerun = failed = 0
    begun = set(started)
    for call in calls:
        if call.id in done:
            known[call.id] = done[call.id]
            skipped += 1
        elif call.id in begun and unfinished == "fail":
            known[call.id] = ToolResultPart(call_id=call.id, content=UNFINISHED, is_error=True)
            failed += 1
        else:
            to_run.append(call)
            rerun += call.id in begun
    return ResumePlan(kind="tools", to_run=tuple(to_run), known=known, calls=calls, skipped=skipped, rerun=rerun,
                      failed=failed)
