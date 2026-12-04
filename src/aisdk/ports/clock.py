"""The clock port. Time is a port so that budgets, retries and timeouts can be tested without waiting.

Chance lives here too (``random_jitter``): like time, it comes from outside the core, which takes it as an argument.
"""
import asyncio
import random
import time
from typing import Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    """Time and sleeping."""

    def now(self) -> float:
        """Seconds on a steady clock: only differences mean something. Used for budgets and durations."""
        ...

    def wall_time(self) -> float:
        """Seconds since the epoch. Used to stamp events."""
        ...

    async def sleep(self, seconds: float) -> None:
        """Wait, without blocking other tasks."""
        ...


class SystemClock:
    """The real clock."""

    def now(self) -> float:
        return time.monotonic()

    def wall_time(self) -> float:
        return time.time()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))


def random_jitter() -> float:
    """A factor between 0.5 and 1 for a retry pause, so that many callers do not come back together."""
    return random.uniform(0.5, 1.0)
