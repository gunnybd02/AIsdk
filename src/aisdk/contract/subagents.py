"""Several agents: a parent gives parts of its task to child agents (subagents) through one tool, the way Claude Code's Task
tool does, and gathers what they give back. A child sees only the task and context it is given, never the parent's
conversation; what it spends counts in the parent's budget.

The same definitions can come from Claude Code's ``.claude/agents/*.md`` files (see ``MultiAgentConfig.agents_dir``), so a team
keeps one set of subagents for both."""
from typing import Literal, Optional

from pydantic import Field

from aisdk.contract.messages import Frozen
from aisdk.contract.output import OutputConfig

SUBAGENT_NAME = r"^[a-z][a-z0-9_-]{0,63}$"


class SubagentConfig(Frozen):
    """One child agent.

    ``model`` is a model string, or None for the parent's own model. ``tools`` names tools of the parent the child may use
    (none by default: a child that needs nothing gets nothing, which keeps its prompt short). ``max_usd`` and ``max_steps`` cap
    one call of the child; the parent's budget caps it too. ``cache``: ``auto`` marks and keys the child's prompt so that calls of
    the same child read each other's cache; ``none`` leaves it uncached, for a child called once, where writing the cache only
    costs more (Claude charges a cache write 1.25 times the normal price). ``output`` makes the child give data that fits a schema.
    ``source`` is the file it was read from, if any."""

    name: str = Field(pattern=SUBAGENT_NAME)
    description: str = Field(min_length=1)
    model: Optional[str] = None
    system: str = ""
    tools: tuple[str, ...] = ()
    max_usd: Optional[float] = Field(default=None, gt=0)
    max_steps: int = Field(default=10, ge=1)
    max_tokens: Optional[int] = Field(default=None, gt=0)
    cache: Literal["auto", "none"] = "auto"
    output: Optional[OutputConfig] = None
    source: Optional[str] = None


class MultiAgentConfig(Frozen):
    """How the parent reaches its children.

    ``tool_name`` is the one tool that gives work to any child (an ``agent`` argument picks which). ``max_depth`` is how deep
    delegation goes: 1 means children cannot delegate further. ``max_parallel`` is how many children run at once in one run.
    ``agents_dir`` is a folder of Claude Code subagent files to load. ``tool_map`` turns the tool names those files use (``Read``,
    ``Grep``...) into the names of this agent's tools; ``model_map`` turns their model aliases (``haiku``, ``sonnet``, ``opus``) into
    model strings (``inherit`` always means the parent's model)."""

    tool_name: str = Field(default="delegate", pattern=r"^[A-Za-z0-9_-]{1,64}$")
    max_depth: int = Field(default=1, ge=1, le=5)
    max_parallel: int = Field(default=4, ge=1, le=32)
    agents_dir: Optional[str] = None
    tool_map: dict[str, str] = Field(default_factory=dict)
    model_map: dict[str, str] = Field(default_factory=dict)
