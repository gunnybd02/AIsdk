"""The budget check: a pure function over what a run has used so far.

A cap is checked only when the run would go on (another model call, or tools to run), never after a final answer, so a
run that finishes on its own is never reported as over budget. The seconds cap is checked between steps, not inside a
call: a call in progress is bounded by the retry timeout, not by the budget.
"""
from dataclasses import dataclass
from typing import Optional

from aisdk.contract.config import Budget
from aisdk.contract.events import BudgetKind
from aisdk.contract.usage import Usage


@dataclass(frozen=True)
class BudgetHit:
    """A cap that was reached. ``used`` is None when the cap cannot be checked (a cost cap with no price)."""

    kind: BudgetKind
    limit: float
    used: Optional[float]


def check_budget(budget: Budget, *, steps: int, usage: Usage, elapsed: float) -> Optional[BudgetHit]:
    """The first cap that is reached, or None.

    Args:
        budget: the caps.
        steps: model calls made so far.
        usage: what the run used so far, the cost known (a number) or unknown (None).
        elapsed: seconds since the run started.

    A cost cap with an unknown cost counts as reached: a limit that cannot be checked would not limit anything.
    """
    if budget.max_steps is not None and steps >= budget.max_steps:
        return BudgetHit("steps", budget.max_steps, steps)
    if budget.max_tokens is not None and usage.total_tokens >= budget.max_tokens:
        return BudgetHit("tokens", budget.max_tokens, usage.total_tokens)
    if budget.max_seconds is not None and elapsed >= budget.max_seconds:
        return BudgetHit("seconds", budget.max_seconds, elapsed)
    if budget.max_usd is not None:
        if usage.cost_usd is None:
            return BudgetHit("usd", budget.max_usd, None)
        if usage.cost_usd >= budget.max_usd:
            return BudgetHit("usd", budget.max_usd, usage.cost_usd)
    return None
