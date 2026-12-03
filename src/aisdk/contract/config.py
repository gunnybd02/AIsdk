"""Configuration of an agent: the part a developer writes in a file instead of in code."""
from typing import Any, Literal, Optional

from pydantic import Field, model_validator

from aisdk.contract.messages import Frozen
from aisdk.contract.output import OutputConfig
from aisdk.contract.subagents import MultiAgentConfig, SubagentConfig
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


class SessionConfig(Frozen):
    """Where conversations are saved. With ``dir`` set, one file per session lives there; without it, nothing is saved
    by the configuration (code can still give an agent its own store)."""

    dir: Optional[str] = None


class ContextConfig(Frozen):
    """How the messages sent to the model are shortened when a conversation gets long.

    ``strategy``: ``none`` (never), ``clear_tool_results`` (replace old tool results by a short note), ``window`` (drop the
    oldest turns) or ``summarize`` (drop them and put a summary in their place, written by ``summary_model``, which
    defaults to the agent's model). Shortening starts when the estimated size passes ``max_tokens``. ``keep_recent`` is how
    many of the latest messages (or tool results) always stay. Cuts move in steps of ``chunk``, so what was sent before
    stays the start of what is sent next, and the provider's cache keeps working between cuts.
    """

    strategy: Literal["none", "clear_tool_results", "window", "summarize"] = "none"
    max_tokens: Optional[int] = Field(default=None, ge=1)
    keep_recent: int = Field(default=6, ge=1)
    chunk: int = Field(default=4, ge=1)
    summary_model: Optional[str] = None
    summary_max_tokens: int = Field(default=1024, ge=1)


class MemoryConfig(Frozen):
    """Long-term memory. With ``dir`` set, items live in a file there. ``tools`` gives the agent memory tools; ``recall``
    is how many items matching the task are put in the system prompt at the start of a run (0 turns that off)."""

    dir: Optional[str] = None
    tools: bool = True
    recall: int = Field(default=0, ge=0, le=20)
    default_ttl_days: Optional[float] = Field(default=None, gt=0)


class InstructionsConfig(Frozen):
    """Rule files (read into the system prompt) and skill folders (listed in it, read when the model asks)."""

    rules: tuple[str, ...] = ()
    skills: tuple[str, ...] = ()


class DurableConfig(Frozen):
    """Durable runs. With ``dir`` set, a checkpoint of each run is kept there, so a run that dies can be resumed, and a call
    that needs approval pauses the run instead of waiting in the process.

    ``unfinished`` is what resume does with a tool call that had begun and left no result, so nobody knows whether it ran:
    ``fail`` closes it with an error the model can read (the call is not repeated), ``rerun`` runs it again.
    """

    dir: Optional[str] = None
    unfinished: Literal["fail", "rerun"] = "fail"


class AgentConfig(Frozen):
    """Everything about an agent that fits in a file. Tools are named ``module:function``."""

    model: str
    fallback: tuple[str, ...] = ()
    system: Optional[str] = None
    max_tokens: int = Field(default=4096, gt=0)
    on_max_tokens: Literal["stop", "continue"] = "stop"
    """What to do when an answer is cut at ``max_tokens``: ``stop`` ends the run as ``truncated``, ``continue`` asks the
    model to go on from where it stopped, at most ``max_continuations`` times in a row."""
    max_continuations: int = Field(default=2, ge=0, le=10)
    stream: bool = False
    tools: tuple[str, ...] = ()
    budget: Budget = Field(default_factory=Budget)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    retry: RetryConfig = Field(default_factory=RetryConfig)
    prices: dict[str, Price] = Field(default_factory=dict)
    policy: PolicyConfig = Field(default_factory=PolicyConfig)
    mcp: tuple[McpServerConfig, ...] = ()
    tool_search: ToolSearchConfig = Field(default_factory=ToolSearchConfig)
    session: SessionConfig = Field(default_factory=SessionConfig)
    context: ContextConfig = Field(default_factory=ContextConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    instructions: InstructionsConfig = Field(default_factory=InstructionsConfig)
    durable: DurableConfig = Field(default_factory=DurableConfig)
    output: Optional[OutputConfig] = None
    """The shape of the final answer: with it, the run's ``output`` is data checked against a schema (see ``OutputConfig``)."""
    subagents: tuple[SubagentConfig, ...] = ()
    """Child agents the agent can give work to (see ``SubagentConfig``); more can come from ``multiagent.agents_dir``."""
    multiagent: MultiAgentConfig = Field(default_factory=MultiAgentConfig)

    @model_validator(mode="after")
    def _distinct_subagents(self) -> "AgentConfig":
        names = [s.name for s in self.subagents]
        twice = sorted({n for n in names if names.count(n) > 1})
        if twice:
            raise ValueError(f"two subagents are named {', '.join(twice)}")
        return self
    provider_options: dict[str, dict[str, Any]] = Field(default_factory=dict)
    """Options for the provider adapters, by provider name: for ``openrouter``, ``only``/``order``/``allow_fallbacks`` to pin
    which hosts serve the model, ``reasoning``, ``base_url``..."""
