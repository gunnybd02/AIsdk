"""From a file to a running agent: read the configuration, find the providers and tools it names, and put the default
middleware in order. This is the top of the package: it may import the core, the adapters and the registry.
"""
import importlib
import json
import tomllib
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Mapping, Optional, Sequence, Union

from pydantic import ValidationError

from aisdk.adapters.mcp import McpServer
from aisdk.contract.config import AgentConfig
from aisdk.contract.errors import ConfigError
from aisdk.contract.model import split_model
from aisdk.core.agent import Agent
from aisdk.core.approval import make_ask
from aisdk.core.cache import CacheMiddleware, PricingMiddleware
from aisdk.core.fallback import FallbackMiddleware
from aisdk.core.guards import guards_middleware
from aisdk.core.pipeline import Middleware
from aisdk.core.policy import policy_middleware
from aisdk.core.retry import RetryMiddleware
from aisdk.core.tools import function_tool
from aisdk.ports.approval import Approver
from aisdk.ports.clock import Clock
from aisdk.ports.model import ModelProvider
from aisdk.ports.tools import Tool
from aisdk.ports.tracer import Tracer
from aisdk.registry import Registry


def _problems(error: ValidationError) -> str:
    lines = []
    for item in error.errors():
        where = ".".join(str(part) for part in item["loc"]) or "configuration"
        if item["type"] == "extra_forbidden":
            lines.append(f"unknown key '{where}'")
        else:
            lines.append(f"{where}: {item['msg']}")
    return "; ".join(lines)


def config_from_dict(data: Mapping[str, Any], *, source: str = "configuration") -> AgentConfig:
    """Check a dictionary against the configuration contract. A wrong key or value raises ``ConfigError`` naming it."""
    try:
        return AgentConfig.model_validate(dict(data))
    except ValidationError as e:
        raise ConfigError(f"{source}: {_problems(e)}") from None


def load_config(path: Union[str, Path]) -> AgentConfig:
    """Read a configuration file: ``.toml`` or ``.json``, or ``.yaml``/``.yml`` when ``pyyaml`` is installed."""
    file = Path(path)
    try:
        text = file.read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"cannot read the configuration {file}: {e.strerror or e}") from None
    suffix = file.suffix.lower()
    try:
        if suffix == ".toml":
            data = tomllib.loads(text)
        elif suffix == ".json":
            data = json.loads(text)
        elif suffix in (".yaml", ".yml"):
            try:
                import yaml
            except ImportError:
                raise ConfigError(f"{file}: reading YAML needs PyYAML: pip install aisdk[yaml]") from None
            try:
                data = yaml.safe_load(text)
            except yaml.YAMLError as e:
                raise ConfigError(f"{file}: not valid YAML ({e})") from None
        else:
            raise ConfigError(f"{file}: the file type {suffix or '(none)'} is not supported; use .toml, .json or .yaml")
    except (tomllib.TOMLDecodeError, json.JSONDecodeError) as e:
        raise ConfigError(f"{file}: not valid {suffix[1:].upper()} ({e})") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{file}: the top level must be a table of keys")
    return config_from_dict(data, source=str(file))


def _tool_from(reference: str) -> Tool:
    module_name, sep, attribute = reference.partition(":")
    if not sep or not module_name or not attribute:
        raise ConfigError(f"tool {reference!r}: write it as module:function")
    try:
        target = getattr(importlib.import_module(module_name), attribute)
    except ImportError as e:
        raise ConfigError(f"tool {reference!r}: cannot import {module_name}: {e}") from None
    except AttributeError:
        raise ConfigError(f"tool {reference!r}: {module_name} has no {attribute}") from None
    if isinstance(target, Tool):
        return target
    if callable(target):
        return function_tool(target)
    raise ConfigError(f"tool {reference!r}: it is neither a tool nor a function")


def build_agent(config: AgentConfig, *, providers: Sequence[ModelProvider] = (), tools: Sequence[Tool] = (),
                tracers: Sequence[Tracer] = (), middleware: Sequence[Middleware] = (),
                tool_middleware: Sequence[Middleware] = (), clock: Optional[Clock] = None,
                registry: Optional[Registry] = None, approver: Optional[Approver] = None) -> Agent:
    """An agent from a configuration.

    The providers that the models of the configuration need are taken from ``providers`` first and the registry after.
    The tools are the ones given plus the ones the configuration names (``module:function``). The model middleware, from
    the outside in: yours, then the fallback chain (when there is one), retry, the cache policy, and the prices (when
    there are some). The tool middleware, from the outside in: yours, the policy (when it has rules or a default other
    than allow), then the guards on results (secrets hidden, untrusted tools marked).

    ``approver`` answers the calls a policy rule marks ``ask``. With none, those calls are denied.

    A configuration with MCP servers cannot be built here, because starting them needs an event loop: use ``open_agent``.
    """
    if config.mcp:
        raise ConfigError("this configuration starts MCP servers, which needs an event loop: "
                          "use `async with open_agent(config) as agent:` instead of build_agent")
    return _build(config, providers, tools, tracers, middleware, tool_middleware, clock, registry, approver)


@asynccontextmanager
async def open_agent(config: AgentConfig, *, providers: Sequence[ModelProvider] = (), tools: Sequence[Tool] = (),
                     tracers: Sequence[Tracer] = (), middleware: Sequence[Middleware] = (),
                     tool_middleware: Sequence[Middleware] = (), clock: Optional[Clock] = None,
                     registry: Optional[Registry] = None, approver: Optional[Approver] = None) -> AsyncIterator[Agent]:
    """Like ``build_agent``, and also starts the MCP servers of the configuration and stops them on the way out.

    Their tools join the agent as ``<server>__<tool>``, so the policy, the approver and the guards apply to them.
    Use the agent only inside the ``async with`` block.
    """
    servers: list[McpServer] = []
    try:
        for server_config in config.mcp:
            server = McpServer(server_config)
            servers.append(server)
            await server.start()
        mcp_tools = [tool for server in servers for tool in server.tools()]
        yield _build(config, providers, [*tools, *mcp_tools], tracers, middleware, tool_middleware, clock, registry,
                     approver)
    finally:
        for server in reversed(servers):
            await server.close()


def _build(config: AgentConfig, providers: Sequence[ModelProvider], tools: Sequence[Tool],
           tracers: Sequence[Tracer], middleware: Sequence[Middleware], tool_middleware: Sequence[Middleware],
           clock: Optional[Clock], registry: Optional[Registry], approver: Optional[Approver]) -> Agent:
    registry = registry or Registry()
    given = {p.provider_id: p for p in providers}
    for model in (config.model, *config.fallback):
        name = split_model(model)[0]
        if not name:
            raise ConfigError(f"the model {model!r} must be written provider/name")
        if name not in given:
            given[name] = registry.create(name)
    stack: list[Middleware] = list(middleware)
    if config.fallback:
        stack.append(FallbackMiddleware(config.fallback))
    stack.append(RetryMiddleware(config.retry, clock))
    stack.append(CacheMiddleware(config.cache))
    if config.prices:
        stack.append(PricingMiddleware(config.prices))
    policy = config.policy
    tool_stack: list[Middleware] = list(tool_middleware)
    if policy.rules or policy.default != "allow":
        ask = make_ask(approver, policy.approval_timeout_s) if approver is not None else None
        tool_stack.append(policy_middleware(policy, ask))
    tool_stack.append(guards_middleware(policy))
    return Agent(model=config.model, providers=list(given.values()),
                 tools=[*tools, *(_tool_from(reference) for reference in config.tools)], system=config.system,
                 budget=config.budget, middleware=stack, tool_middleware=tool_stack, tracers=tracers,
                 clock=clock, stream=config.stream, max_tokens=config.max_tokens, tool_search=config.tool_search)
