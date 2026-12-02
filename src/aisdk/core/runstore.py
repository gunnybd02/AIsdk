"""An in-memory run store: for tests, and for programs that resume within one process."""
from typing import Optional

from aisdk.contract.durable import RunCheckpoint
from aisdk.ports.clock import Clock, SystemClock
from aisdk.ports.runstore import check_run_id, stored


class InMemoryRunStore:
    """Checkpoints kept in a dictionary. Gone when the process ends."""

    def __init__(self, clock: Optional[Clock] = None) -> None:
        self._clock = clock or SystemClock()
        self._runs: dict[str, RunCheckpoint] = {}

    async def load(self, run_id: str) -> Optional[RunCheckpoint]:
        return self._runs.get(check_run_id(run_id))

    async def save(self, checkpoint: RunCheckpoint, expected_version: Optional[int]) -> RunCheckpoint:
        check_run_id(checkpoint.run_id)
        kept = stored(checkpoint, self._runs.get(checkpoint.run_id), expected_version, self._clock.wall_time())
        self._runs[kept.run_id] = kept
        return kept

    async def list(self) -> list[str]:
        return sorted(self._runs)

    async def delete(self, run_id: str) -> bool:
        return self._runs.pop(check_run_id(run_id), None) is not None
