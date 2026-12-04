"""From a file to a running agent: read the configuration, find the providers and tools it names, and put the default
middleware in order. This is the top of the package: it may import the core, the adapters and the registry.
"""
import importlib
import logging
import json
import tomllib
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Mapping, Optional, Sequence, Union

from pydantic import ValidationError

from aisdk.adapters.filememory import FileMemoryStore
from aisdk.adapters.filerun import FileRunStore
from aisdk.adapters.filesession import FileSessionStore
from aisdk.adapters.mcp import McpServer
from aisdk.contract.config import AgentConfig
from aisdk.contract.gateway import GatewayConfig
from aisdk.contract.output import OutputConfig
from aisdk.contract.errors import ConfigError
from aisdk.contract.model import split_model
from aisdk.core.agent import Agent, ResumeApprover, current_session
from aisdk.core.approval import make_ask
from aisdk.core.cache import CacheMiddleware, PricingMiddleware
from aisdk.core.fallback import FallbackMiddleware
from aisdk.core.context import context_middleware
from aisdk.core.guards import guards_middleware
from aisdk.core.memory import memory_tools
from aisdk.adapters.claude_agents import load_claude_agents
from aisdk.core.output import OutputSpec
from aisdk.core.subagents import build_children
from aisdk.core.pipeline import Middleware, compose
from aisdk.core.policy import policy_middleware
from aisdk.core.retry import RetryMiddleware
from aisdk.core.runner import ModelRouter
from aisdk.adapters.skills import discover_skills, load_rules, skill_tools, skills_system
from aisdk.core.tools import function_tool
from aisdk.ports.approval import Approver
from aisdk.ports.clock import Clock
from aisdk.ports.memory import MemoryStore
from aisdk.ports.model import ModelProvider
from aisdk.ports.runstore import RunStore
from aisdk.ports.session import SessionStore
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


_SECRET_KEYS = ("api_key", "apikey", "key", "token", "secret", "password", "authorization")


def gateway_config_from_dict(data: Mapping[str, Any], *, source: str = "gateway configuration") -> GatewayConfig:
    """Check a dictionary against the gateway's configuration. A key in the file is refused with a hint: name the variable
    that holds it in ``key_env`` instead."""
    secrets = sorted(k for k in data if str(k).lower().replace("-", "_") in _SECRET_KEYS)
    if secrets:
        raise ConfigError(f"{source}: {', '.join(secrets)}: an API key never goes in the configuration file; name the environment "
                          "variable that holds it in key_env")
    try:
        return GatewayConfig.model_validate(dict(data))
    except ValidationError as e:
        raise ConfigError(f"{source}: {_problems(e)}") from None


def load_gateway_config(path: Union[str, Path]) -> GatewayConfig:
    """Read the gateway's configuration file (the same formats as the agent's)."""
    file = Path(path)
    return gateway_config_from_dict(_read_table(file), source=str(file))


def load_config(path: Union[str, Path]) -> AgentConfig:
    """Read a configuration file: ``.toml`` or ``.json``, or ``.yaml``/``.yml`` when ``pyyaml`` is installed."""
    file = Path(path)
    return config_from_dict(_read_table(file), source=str(file))


def _read_table(file: Path) -> dict:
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
    return data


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


def output_spec(config: OutputConfig, *, base: Union[str, Path, None] = None) -> OutputSpec:
    """The output spec of a configuration: its schema written in the file, read from ``schema_file`` (a JSON file, relative to
    ``base`` or the working folder), or made from the pydantic model ``module:Class``. A wrong one is a ``ConfigError``."""
    if config.model is not None:
        module_name, _, attribute = config.model.partition(":")
        try:
            model = getattr(importlib.import_module(module_name), attribute)
        except ImportError as e:
            raise ConfigError(f"output model {config.model!r}: cannot import {module_name}: {e}") from None
        except AttributeError:
            raise ConfigError(f"output model {config.model!r}: {module_name} has no {attribute}") from None
        try:
            return OutputSpec.from_config(config, model=model)
        except ConfigError:
            raise
        except Exception as e:  # not a type pydantic can read
            raise ConfigError(f"output model {config.model!r}: {e}") from None
    if config.schema_file is not None:
        file = Path(config.schema_file)
        if not file.is_absolute() and base is not None:
            file = Path(base) / file
        try:
            schema = json.loads(file.read_text(encoding="utf-8"))
        except OSError as e:
            raise ConfigError(f"output schema_file {file}: cannot read it: {e.strerror or e}") from None
        except json.JSONDecodeError as e:
            raise ConfigError(f"output schema_file {file}: not valid JSON ({e})") from None
        if not isinstance(schema, (dict, bool)):
            raise ConfigError(f"output schema_file {file}: a JSON Schema is an object")
        return OutputSpec.from_config(config, schema=schema)
    return OutputSpec.from_config(config)


def build_agent(config: AgentConfig, *, providers: Sequence[ModelProvider] = (), tools: Sequence[Tool] = (),
                tracers: Sequence[Tracer] = (), middleware: Sequence[Middleware] = (),
                tool_middleware: Sequence[Middleware] = (), clock: Optional[Clock] = None,
                registry: Optional[Registry] = None, approver: Optional[Approver] = None,
                session_store: Optional[SessionStore] = None, memory_store: Optional[MemoryStore] = None,
                run_store: Optional[RunStore] = None) -> Agent:
    """An agent from a configuration.

    The providers that the models of the configuration need are taken from ``providers`` first and the registry after.
    The tools are the ones given plus the ones the configuration names (``module:function``). The model middleware, from
    the outside in: yours, then the fallback chain (when there is one), retry, the cache policy, and the prices (when
    there are some). The tool middleware, from the outside in: yours, the policy (when it has rules or a default other
    than allow), then the guards on results (secrets hidden, untrusted tools marked).

    ``approver`` answers the calls a policy rule marks ``ask``. With none, those calls are denied; in a durable run (see
    below) they pause the run instead.

    Durable runs: with ``durable.dir`` (or ``run_store``) every run is checkpointed, ``agent.resume(run_id)`` carries a dead
    run on, and a call marked ``ask`` with no ``approver`` pauses the run (``stop == "paused"``) until ``resume`` gives a
    decision. An ``approver`` given here still answers live, as without durable runs.

    Sessions, memory, context and instructions: ``session_store`` and ``memory_store`` replace the file stores that
    ``session.dir`` and ``memory.dir`` would make. With ``context.strategy`` set, the model middleware gets the compaction
    in front of the fallback chain, so a summary's cost reaches the usage of the answer. Rules files and skill folders are
    read here, relative to the working directory, and a wrong path is a ``ConfigError`` now, not in the middle of a run.

    A configuration with MCP servers cannot be built here, because starting them needs an event loop: use ``open_agent``.
    """
    if config.mcp:
        raise ConfigError("this configuration starts MCP servers, which needs an event loop: "
                          "use `async with open_agent(config) as agent:` instead of build_agent")
    return _build(config, providers, tools, tracers, middleware, tool_middleware, clock, registry, approver,
                  session_store, memory_store, run_store)


@asynccontextmanager
async def open_agent(config: AgentConfig, *, providers: Sequence[ModelProvider] = (), tools: Sequence[Tool] = (),
                     tracers: Sequence[Tracer] = (), middleware: Sequence[Middleware] = (),
                     tool_middleware: Sequence[Middleware] = (), clock: Optional[Clock] = None,
                     registry: Optional[Registry] = None, approver: Optional[Approver] = None,
                     session_store: Optional[SessionStore] = None,
                     memory_store: Optional[MemoryStore] = None,
                     run_store: Optional[RunStore] = None) -> AsyncIterator[Agent]:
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
                     approver, session_store, memory_store, run_store)
    finally:
        for server in reversed(servers):
            await server.close()


def _build(config: AgentConfig, providers: Sequence[ModelProvider], tools: Sequence[Tool],
           tracers: Sequence[Tracer], middleware: Sequence[Middleware], tool_middleware: Sequence[Middleware],
           clock: Optional[Clock], registry: Optional[Registry], approver: Optional[Approver],
           session_store: Optional[SessionStore] = None, memory_store: Optional[MemoryStore] = None,
           run_store: Optional[RunStore] = None) -> Agent:
    registry = registry or Registry()
    given = {p.provider_id: p for p in providers}
    children = list(config.subagents)
    if config.multiagent.agents_dir:
        found, warnings = load_claude_agents(config.multiagent.agents_dir, tool_map=config.multiagent.tool_map,
                                             model_map=config.multiagent.model_map)
        clash = sorted({c.name for c in found} & {c.name for c in children})
        if clash:
            raise ConfigError(f"subagent {', '.join(clash)} is both in [[subagents]] and in {config.multiagent.agents_dir}")
        children += found
        for warning in warnings:
            logging.getLogger("aisdk").info(warning)
    used = set()
    for model in (config.model, *config.fallback, *(c.model for c in children if c.model)):
        name = split_model(model)[0]
        if not name:
            raise ConfigError(f"the model {model!r} must be written provider/name")
        used.add(name)
        if name not in given:
            given[name] = registry.create(name, config.provider_options.get(name))
    unused = sorted(set(config.provider_options) - used)
    if unused:
        raise ConfigError(f"provider_options names {', '.join(unused)}, but no model of the configuration uses "
                          f"{'it' if len(unused) == 1 else 'them'} (the models use: {', '.join(sorted(used))})")
    stack: list[Middleware] = list(middleware)
    if config.context.strategy != "none":
        summarizer = None
        if config.context.strategy == "summarize":  # a summary is a model call: retried and priced like the others
            summary_stack: list[Middleware] = [RetryMiddleware(config.retry, clock)]
            if config.prices:
                summary_stack.append(PricingMiddleware(config.prices))
            summarizer = compose(summary_stack, ModelRouter(list(given.values())).route)
        stack.append(context_middleware(config.context, summarizer))
    if config.fallback:
        stack.append(FallbackMiddleware(config.fallback))
    stack.append(RetryMiddleware(config.retry, clock))
    stack.append(CacheMiddleware(config.cache))
    if config.prices:
        stack.append(PricingMiddleware(config.prices))
    policy = config.policy
    tool_stack: list[Middleware] = list(tool_middleware)
    runs = run_store or (FileRunStore(config.durable.dir, clock) if config.durable.dir else None)
    if runs is not None and approver is None:
        approver = ResumeApprover()  # nobody to ask now: a call that needs a person pauses the run
    if policy.rules or policy.default != "allow":
        ask = make_ask(approver, policy.approval_timeout_s) if approver is not None else None
        tool_stack.append(policy_middleware(policy, ask))
    tool_stack.append(guards_middleware(policy))

    sessions = session_store or (FileSessionStore(config.session.dir, clock) if config.session.dir else None)
    memory = memory_store or (FileMemoryStore(config.memory.dir, clock) if config.memory.dir else None)
    all_tools = [*tools, *(_tool_from(reference) for reference in config.tools)]
    if memory is not None and config.memory.tools:
        all_tools += memory_tools(memory, clock=clock, default_ttl_days=config.memory.default_ttl_days,
                                  session_id=current_session.get)
    extra_system = list(load_rules(config.instructions.rules))
    skills = discover_skills(config.instructions.skills)
    listing = skills_system(skills)
    if listing is not None:
        extra_system.append(listing)
    all_tools += skill_tools(skills)
    if children:
        child_stack: list[Middleware] = [*middleware, RetryMiddleware(config.retry, clock)]
        if config.prices:
            child_stack.append(PricingMiddleware(config.prices))
        all_tools.append(build_children(children, limits=config.multiagent, parent_model=config.model,
                                        providers=list(given.values()), tools={t.spec.name: t for t in all_tools},
                                        middleware=child_stack, clock=clock, output_for=output_spec, max_tokens=config.max_tokens))
    return Agent(model=config.model, providers=list(given.values()), tools=all_tools, system=config.system,
                 budget=config.budget, middleware=stack, tool_middleware=tool_stack, tracers=tracers,
                 clock=clock, stream=config.stream, max_tokens=config.max_tokens, tool_search=config.tool_search,
                 on_max_tokens=config.on_max_tokens, max_continuations=config.max_continuations,
                 extra_system=extra_system, session_store=sessions, memory=memory, recall=config.memory.recall,
                 run_store=runs, unfinished=config.durable.unfinished,
                 output=output_spec(config.output) if config.output is not None else None)
