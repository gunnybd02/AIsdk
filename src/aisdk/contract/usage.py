"""Usage: tokens and cost of a model call, on one convention for every provider.

The convention follows OpenTelemetry GenAI: ``input_tokens`` counts ALL input tokens, cached ones included, so
``cache_read_tokens`` and ``cache_write_tokens`` are subsets of it. Providers report this in different ways; an adapter
converts what its provider reports into this shape.
"""
from typing import Optional

from pydantic import Field

from aisdk.contract.messages import Frozen


class Usage(Frozen):
    """Token counts and cost of one call, or the sum over a run."""

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)
    cost_usd: Optional[float] = None  # None means unknown, never 0

    @classmethod
    def zero(cls) -> "Usage":
        """The start of a sum: nothing used yet and the cost known (0.0)."""
        return cls(cost_usd=0.0)

    @property
    def total_tokens(self) -> int:
        """Input plus output tokens."""
        return self.input_tokens + self.output_tokens

    @property
    def cache_hit_rate(self) -> Optional[float]:
        """Share of input tokens read from the cache; None when there was no input."""
        if self.input_tokens <= 0:
            return None
        return self.cache_read_tokens / self.input_tokens

    def plus(self, other: "Usage") -> "Usage":
        """The sum of two usages. The cost is unknown (None) as soon as one side is unknown."""
        cost = None if self.cost_usd is None or other.cost_usd is None else self.cost_usd + other.cost_usd
        return Usage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
            cost_usd=cost,
        )


class Price(Frozen):
    """Price of a model in USD per million tokens. The SDK ships no prices: they change, the user supplies them."""

    input_per_mtok: float = Field(ge=0)
    output_per_mtok: float = Field(ge=0)
    cache_read_per_mtok: Optional[float] = Field(default=None, ge=0)
    cache_write_per_mtok: Optional[float] = Field(default=None, ge=0)
