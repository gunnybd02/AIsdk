"""What the runner shares with a tool that gives work to another agent: the id of the call being run, and the purse.

The runner sets both for each batch of tool calls; the delegate tool (``core.subagents``) reads them. They live here, apart
from both, so that the runner does not import the subagents module, which builds agents, which import the runner.
"""
import asyncio
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Optional

from aisdk.contract.errors import ToolError

CALL_ID: ContextVar[str] = ContextVar("aisdk_tool_call_id", default="")


@dataclass
class Purse:
    """What the run may still spend on children, set by the runner for each batch of tool calls. ``spent`` is the run's known
    cost so far; ``held`` is what running children hold; ``slots`` limits how many run at once."""

    max_usd: Optional[float] = None
    spent: float = 0.0
    held: float = 0.0
    slots: Optional[asyncio.Semaphore] = None
    waiting: int = 0  # child calls of this batch that have not taken their share yet

    def hold(self, wanted: Optional[float]) -> Optional[float]:
        """The cap of a child call: its share of what is left (split with the calls still waiting), and no more than it wants.
        ``ToolError`` when nothing is left."""
        if self.max_usd is None:
            return wanted
        left = self.max_usd - self.spent - self.held
        if left <= 0:
            raise ToolError(f"not run: the budget of ${self.max_usd:.4f} is spent")
        share = left / max(1, self.waiting)
        cap = share if wanted is None else min(wanted, share)
        self.held += cap
        return cap

    def settle(self, held: Optional[float], used: float) -> None:
        if self.max_usd is not None and held is not None:
            self.held -= held
        self.spent += used


PURSE: ContextVar[Optional[Purse]] = ContextVar("aisdk_purse", default=None)
