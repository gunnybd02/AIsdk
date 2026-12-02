"""Approvers for tests: ones that answer from a script, and one that waits until the test lets it go."""
import asyncio
from typing import Callable, Optional, Sequence, Union

from aisdk.ports.approval import ApprovalDecision, ApprovalRequest

Answer = Union[bool, str, ApprovalDecision, BaseException]


class ScriptedApprover:
    """Answers each request from a list, in order; once the list is used up it repeats ``otherwise``.

    An answer is ``True`` (approve), ``False`` (refuse), a string (refuse with that reason), an ``ApprovalDecision``,
    or an exception (raised). Every request it gets is kept in ``requests``.
    """

    def __init__(self, answers: Sequence[Answer] = (), otherwise: Answer = False) -> None:
        self._answers = list(answers)
        self._otherwise = otherwise
        self.requests: list[ApprovalRequest] = []

    async def ask(self, request: ApprovalRequest) -> ApprovalDecision:
        self.requests.append(request)
        answer = self._answers.pop(0) if self._answers else self._otherwise
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, ApprovalDecision):
            return answer
        if isinstance(answer, bool):
            return ApprovalDecision(approved=answer, by="scripted")
        return ApprovalDecision(approved=False, reason=answer, by="scripted")


class HangingApprover:
    """Never answers until ``release`` is called. For testing the time limit and the cancel."""

    def __init__(self, on_wait: Optional[Callable[[], None]] = None) -> None:
        self._released = False
        self._on_wait = on_wait
        self.requests: list[ApprovalRequest] = []

    async def ask(self, request: ApprovalRequest) -> ApprovalDecision:
        self.requests.append(request)
        if self._on_wait is not None:
            self._on_wait()
        while not self._released:
            await asyncio.sleep(0.005)
        return ApprovalDecision(approved=True, by="released")

    def release(self) -> None:
        """Let the waiting request be approved."""
        self._released = True
