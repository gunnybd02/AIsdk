"""Several agents: one ``delegate`` tool gives work to child agents and brings back what they give.

Why one tool for every child, with the child's name as an argument (as Claude Code's Task tool does), and not a tool per child:
the parent's prompt keeps one tool definition whatever the number of children, so it stays short and the same from call to call,
which is what a prompt cache needs.

Money. Every child call is capped: by the child's own ``max_usd`` and by its share of what the parent may still spend, whichever
is smaller. Children given work in the same reply split what is left between them, and each holds its share while it runs
(``Purse``), so together they cannot be given more than the parent has; what a child did not use goes back when it ends. (A model
call cannot be stopped half way, so a child can still go over its cap by the cost of its last call.) What a child spent reaches the parent's
usage (the runner adds the ``SubagentFinished`` usage to the state), so the parent's budget stops the run when children used it up.

Cache. A child sees only the task and context it is given, never the parent's conversation; its system text and tools are fixed
by its definition, and its cache key is its name (``subagent:<name>``), not the run: calls of the same child start with the same
prefix and send the same key, so a later call reads what an earlier one put in the cache. ``cache = "none"`` turns marks and key
off for a child called once, where writing the cache would only cost more.
"""
import asyncio
import json
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional, Sequence

from aisdk.contract.config import Budget, CacheConfig
from aisdk.contract.errors import ConfigError, ToolError
from aisdk.contract.events import SubagentFinished, SubagentStarted
from aisdk.contract.model import ToolSpec
from aisdk.contract.output import OutputConfig
from aisdk.contract.subagents import MultiAgentConfig, SubagentConfig
from aisdk.contract.usage import Usage
from aisdk.core.cache import CacheMiddleware
from aisdk.core.output import OutputSpec
from aisdk.core.pipeline import Middleware, emit
from aisdk.ports.tools import Tool

DEPTH: ContextVar[int] = ContextVar("aisdk_subagent_depth", default=0)
CALL_ID: ContextVar[str] = ContextVar("aisdk_tool_call_id", default="")


def cache_key_of(name: str) -> str:
    return f"subagent:{name}"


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


@dataclass
class Subagent:
    """A child: its definition, the agent that runs it, and its output spec when it must give data."""

    config: SubagentConfig
    agent: Any  # an ``Agent``: run(task, *, output=..., budget=...)
    output: Optional[OutputSpec] = None


@dataclass
class DelegateTool:
    """The tool the parent calls to give work to a child: ``{"agent": name, "task": ..., "context": ...}``."""

    limits: MultiAgentConfig = field(default_factory=MultiAgentConfig)
    children: dict[str, Subagent] = field(default_factory=dict)

    @property
    def spec(self) -> ToolSpec:
        names = sorted(self.children)
        listing = "\n".join(f"- {n}: {self.children[n].config.description}" for n in names)
        return ToolSpec(
            name=self.limits.tool_name,
            description=("Give a part of the work to another agent and get its answer back. The agent sees only the task and "
                         "the context you write here, not this conversation, so put in them everything it needs. Several calls "
                         "in one reply run at the same time. The agents:\n" + listing),
            input_schema={"type": "object", "required": ["agent", "task"], "additionalProperties": False, "properties": {
                "agent": {"type": "string", "enum": names, "description": "which agent does it"},
                "task": {"type": "string", "description": "what it must do, on its own"},
                "context": {"type": "string", "description": "facts it needs that are only in this conversation"}}},
        )

    async def call(self, arguments: dict[str, Any]) -> str:
        name, task = arguments.get("agent"), str(arguments.get("task") or "").strip()
        child = self.children.get(name) if isinstance(name, str) else None
        if child is None:
            raise ToolError(f"there is no agent {name!r}; the agents are {', '.join(sorted(self.children))}")
        if not task:
            raise ToolError("the task is empty")
        depth = DEPTH.get()
        if depth >= self.limits.max_depth:
            raise ToolError(f"not run: agents may only delegate {self.limits.max_depth} level(s) deep")
        purse = PURSE.get() or Purse()
        if purse.slots is None:
            purse.slots = asyncio.Semaphore(self.limits.max_parallel)
        context = str(arguments.get("context") or "").strip()
        prompt = f"{task}\n\nContext:\n{context}" if context else task
        call_id = CALL_ID.get()
        purse.waiting += 1
        await asyncio.sleep(0)  # the other calls of the same reply register before anyone takes a share
        async with purse.slots:
            try:
                cap = purse.hold(child.config.max_usd)
            finally:
                purse.waiting -= 1
            emit(SubagentStarted(call_id=call_id, name=child.config.name, model=child.agent.model, depth=depth + 1,
                                 task=task[:200]))
            started = time.monotonic()
            token = DEPTH.set(depth + 1)
            try:
                result = await child.agent.run(prompt, output=child.output,
                                               budget=Budget(max_steps=child.config.max_steps, max_usd=cap))
            except Exception as e:  # a child that fails must not take the parent down
                purse.settle(cap, 0.0)
                emit(SubagentFinished(call_id=call_id, name=child.config.name, stop="error", steps=0, usage=Usage.zero(),
                                      seconds=round(time.monotonic() - started, 3), error=f"{type(e).__name__}: {e}"))
                raise ToolError(f"{child.config.name} failed: {type(e).__name__}: {e}") from None
            finally:
                DEPTH.reset(token)
            purse.settle(cap, result.usage.cost_usd or 0.0)
            emit(SubagentFinished(call_id=call_id, name=child.config.name, stop=result.stop, steps=result.steps,
                                  usage=result.usage, seconds=round(time.monotonic() - started, 3), error=result.error))
        if result.output is not None:
            return json.dumps(result.output, ensure_ascii=False)
        if result.stop not in ("completed", "truncated"):
            raise ToolError(f"{child.config.name} stopped ({result.stop})" + (f": {result.error}" if result.error else "")
                            + (f". What it had: {result.text[:2000]}" if result.text else ""))
        return result.text


def build_children(configs: Sequence[SubagentConfig], *, limits: MultiAgentConfig, parent_model: str, providers: Sequence[Any],
                   tools: Mapping[str, Tool], middleware: Sequence[Middleware] = (), clock: Any = None,
                   output_for: Callable[[OutputConfig], OutputSpec] = OutputSpec.from_config,
                   max_tokens: int = 4096) -> DelegateTool:
    """The delegate tool, with a child agent for each definition.

    ``tools`` are the parent's tools by name; a child gets those its definition names (``*``: all of them). ``middleware`` is put around every child's
    model calls (retry, pricing...), and each child adds its own cache middleware after it, as its ``cache`` says. With
    ``max_depth`` above 1, children get the delegate tool too."""
    from aisdk.core.agent import Agent  # here: the agent module imports the runner, which imports this one

    delegate = DelegateTool(limits=limits)
    for config in configs:
        if "*" in config.tools:  # every tool of the parent, as a Claude Code subagent with no tools line gets
            config = config.model_copy(update={"tools": tuple(sorted(tools))})
        missing = [t for t in config.tools if t not in tools]
        if missing:
            raise ConfigError(f"subagent {config.name!r}: no tool named {', '.join(missing)}; the agent's tools are "
                              f"{', '.join(sorted(tools)) or 'none'}")
        if config.name in delegate.children:
            raise ConfigError(f"two subagents are named {config.name!r}")
        own = [tools[t] for t in config.tools]
        if limits.max_depth > 1:
            own.append(delegate)
        cache = CacheMiddleware(CacheConfig(mode=config.cache))
        agent = Agent(model=config.model or parent_model, providers=providers, tools=own, system=config.system or None,
                      budget=Budget(max_steps=config.max_steps), middleware=[*middleware, cache], clock=clock,
                      max_tokens=config.max_tokens or max_tokens,
                      session_id=cache_key_of(config.name) if config.cache == "auto" else None)
        delegate.children[config.name] = Subagent(config, agent, output_for(config.output) if config.output else None)
    return delegate
