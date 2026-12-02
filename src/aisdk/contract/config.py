"""Configuration of an agent: the part a developer writes in a file instead of in code."""
from typing import Literal, Optional

from pydantic import Field

from aisdk.contract.messages import Frozen
from aisdk.contract.usage import Price


class Budget(Frozen):
    """Caps for one run. ``None`` means no cap. The default caps the number of model calls, so a run never loops forever."""

    max_steps: Optional[int] = Field(default=25, ge=1)
    max_tokens: Optional[int] = Field(default=None, ge=1)
    max_seconds: Optional[float] = Field(default=None, gt=0)
    max_usd: Optional[float] = Field(default=None, gt=0)


class CacheConfig(Frozen):
    """Prompt cache: ``auto`` lets the provider rules decide where to mark the cacheable prefix, ``none`` turns it off."""

    mode: Literal["auto", "none"] = "auto"
    ttl: Literal["5m", "1h"] = "5m"


class RetryConfig(Frozen):
    """How a failed model call is tried again."""

    max_attempts: int = Field(default=3, ge=1)
    base_delay_s: float = Field(default=0.5, ge=0)
    max_delay_s: float = Field(default=30.0, ge=0)
    timeout_s: Optional[float] = Field(default=60.0, gt=0)


class AgentConfig(Frozen):
    """Everything about an agent that fits in a file. Tools are named ``module:function``."""

    model: str
    fallback: tuple[str, ...] = ()
    system: Optional[str] = None
    max_tokens: int = Field(default=4096, gt=0)
    stream: bool = False
    tools: tuple[str, ...] = ()
    budget: Budget = Field(default_factory=Budget)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    retry: RetryConfig = Field(default_factory=RetryConfig)
    prices: dict[str, Price] = Field(default_factory=dict)
