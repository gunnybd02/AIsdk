"""The run store port: where the checkpoints of durable runs live."""
from typing import Optional, Protocol, runtime_checkable

from aisdk.contract.durable import RunCheckpoint
from aisdk.contract.errors import AisdkError
from aisdk.ports.session import check_session_id


class RunConflict(AisdkError):
    """A save was based on a version that is no longer the current one: another process saved this run in between."""


def check_run_id(run_id: str) -> str:
    """Return the id if it is safe to use as a file name, else raise ``ConfigError`` (same rules as a session id)."""
    return check_session_id(run_id)


def stored(checkpoint: RunCheckpoint, current: Optional[RunCheckpoint], expected: Optional[int], now: float) -> RunCheckpoint:
    """The checkpoint as it will be kept, or ``RunConflict`` when ``expected`` is not the current version."""
    have = current.version if current is not None else None
    if have != expected:
        raise RunConflict(f"run {checkpoint.run_id!r} is at version {have}, not {expected}: "
                          "another process saved it; load it again")
    return checkpoint.model_copy(update={"version": (have or 0) + 1, "updated_at": now})


@runtime_checkable
class RunStore(Protocol):
    """Keeps one checkpoint per run. Every method may be slow; none may block the event loop."""

    async def load(self, run_id: str) -> Optional[RunCheckpoint]:
        """The saved checkpoint, or None when there is none."""
        ...

    async def save(self, checkpoint: RunCheckpoint, expected_version: Optional[int]) -> RunCheckpoint:
        """Save a checkpoint and return it as stored (new ``version`` and ``updated_at``).

        ``expected_version`` is the version the caller read (None for a run not saved yet). When it is not the current
        version, nothing is written and ``RunConflict`` is raised.
        """
        ...

    async def list(self) -> list[str]:
        """The ids of the saved runs, sorted."""
        ...

    async def delete(self, run_id: str) -> bool:
        """Remove a run. True when there was one."""
        ...
