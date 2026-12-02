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


class PolicyRule(Frozen):
    """One rule of the tool policy. ``tool`` is a name pattern (``*`` and ``?``); ``when`` maps an argument name to a
    pattern its value must match (all must). The first rule that matches a call decides."""

    tool: str = "*"
    action: Literal["allow", "deny", "ask"]
    when: dict[str, str] = Field(default_factory=dict)
    reason: str = ""
    name: Optional[str] = None


class PolicyConfig(Frozen):
    """Rules for tool calls, and what is done to their results.

    ``default`` applies when no rule matches. ``redact`` adds regular expressions to the built-in secret patterns
    (turned off by ``redact_builtin=False``). Results of tools matching ``untrusted`` are wrapped as untrusted content.
    """

    rules: tuple[PolicyRule, ...] = ()
    default: Literal["allow", "deny", "ask"] = "allow"
    approval_timeout_s: Optional[float] = Field(default=300.0, gt=0)
    redact: tuple[str, ...] = ()
    redact_builtin: bool = True
    untrusted: tuple[str, ...] = ()


class McpServerConfig(Frozen):
    """An MCP server started as a child process and spoken to over stdio. Its tools are named ``<name>__<tool>``."""

    name: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    command: tuple[str, ...] = Field(min_length=1)
    env: dict[str, str] = Field(default_factory=dict)
    timeout_s: float = Field(default=30.0, gt=0)


class ToolSearchConfig(Frozen):
    """Send tool descriptions only when asked for: at first the model sees the ``pinned`` tools and ``tool_search``."""

    enabled: bool = False
    pinned: tuple[str, ...] = ()
    max_results: int = Field(default=5, ge=1)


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
    policy: PolicyConfig = Field(default_factory=PolicyConfig)
    mcp: tuple[McpServerConfig, ...] = ()
    tool_search: ToolSearchConfig = Field(default_factory=ToolSearchConfig)
