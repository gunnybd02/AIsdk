"""Sessions in the core: an in-memory store, and the repair of a conversation that stopped half way.

A conversation can stop in the middle of a turn: the run was cancelled while tools ran, or the process died. Then the last
assistant message asks for tools that have no result. Providers refuse such a conversation, so before a saved session is
used again, ``repair_messages`` closes each call that has no result with an error result the model can read.
"""
from typing import Optional, Sequence

from aisdk.contract.memory import Session
from aisdk.contract.messages import Message, ToolCallPart, ToolResultPart
from aisdk.ports.clock import Clock, SystemClock
from aisdk.ports.session import SessionConflict, check_session_id

INTERRUPTED = "this tool did not finish: the run was interrupted before it returned a result"


def repair_messages(messages: Sequence[Message]) -> tuple[tuple[Message, ...], int]:
    """Close every tool call that has no result. Returns the messages and how many calls were closed.

    The result of a call must come in the message right after the assistant message that made it. A missing result is
    added to that message when it is a message of results, or in a new message put in between. A conversation that is
    whole comes back unchanged, and repairing twice changes nothing more.
    """
    repaired: list[Message] = []
    closed = 0
    items = list(messages)
    index = 0
    while index < len(items):
        message = items[index]
        repaired.append(message)
        index += 1
        calls = message.tool_calls if message.role == "assistant" else ()
        if not calls:
            continue
        following = items[index] if index < len(items) else None
        answered = _result_ids(following) if following is not None and following.role == "user" else set()
        missing = [call for call in calls if call.id not in answered]
        if not missing:
            continue
        closed += len(missing)
        results = tuple(_interrupted(call) for call in missing)
        if following is not None and following.role == "user" and answered:
            repaired.append(Message(role="user", content=following.content + results))
            index += 1
        else:
            repaired.append(Message(role="user", content=results))
    return tuple(repaired), closed


def _result_ids(message: Message) -> set[str]:
    return {part.call_id for part in message.content if isinstance(part, ToolResultPart)}


def _interrupted(call: ToolCallPart) -> ToolResultPart:
    return ToolResultPart(call_id=call.id, content=INTERRUPTED, is_error=True)


class InMemorySessionStore:
    """Sessions kept in a dictionary. Gone when the process ends; for tests, short programs and servers that save elsewhere."""

    def __init__(self, clock: Optional[Clock] = None) -> None:
        self._clock = clock or SystemClock()
        self._sessions: dict[str, Session] = {}

    async def load(self, session_id: str) -> Optional[Session]:
        return self._sessions.get(check_session_id(session_id))

    async def save(self, session_id: str, messages: Sequence[Message], expected_version: Optional[int]) -> int:
        check_session_id(session_id)
        current = self._sessions.get(session_id)
        have = current.version if current is not None else None
        if have != expected_version:
            raise SessionConflict(f"session {session_id!r} is at version {have}, not {expected_version}: "
                                  "it was saved by someone else; load it again")
        version = (have or 0) + 1
        self._sessions[session_id] = Session(session_id=session_id, version=version, messages=tuple(messages),
                                             updated_at=self._clock.wall_time())
        return version

    async def list(self) -> list[str]:
        return sorted(self._sessions)

    async def delete(self, session_id: str) -> bool:
        return self._sessions.pop(check_session_id(session_id), None) is not None
