"""Cancelling a run from outside."""
import asyncio

from aisdk.contract.errors import RunCancelled


class CancelToken:
    """Hand one to ``Agent.run`` and call ``cancel()`` to stop the run.

    The run stops at the next await: a model call or a tool in progress is cancelled, a tool that holds something is
    told to clean up, and the run ends with ``stop="cancelled"``. Call ``cancel()`` from the thread that runs the loop.
    """

    def __init__(self) -> None:
        self._event = asyncio.Event()

    def cancel(self) -> None:
        """Ask the run to stop. Calling it again does nothing."""
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        """Whether ``cancel()`` was called."""
        return self._event.is_set()

    async def wait(self) -> None:
        """Wait until the token is cancelled."""
        await self._event.wait()

    def raise_if_cancelled(self) -> None:
        """For a tool that works in loops: raise ``RunCancelled`` if the run was cancelled."""
        if self.is_cancelled:
            raise RunCancelled("the run was cancelled")
