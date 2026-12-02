"""AIsdk: a small SDK that sits inside an agent's code.

The public surface is small on purpose. Names are loaded on first use, so importing ``aisdk`` stays cheap and never
pulls an adapter. Everything not listed in ``__all__`` is internal and may change without notice.
"""
from __future__ import annotations

import importlib
from typing import Any

__version__ = "0.1.0.dev0"

# public name -> module that defines it
_EXPORTS = {
    "Agent": "aisdk.core.agent",
    "CancelToken": "aisdk.core.cancel",
    "function_tool": "aisdk.core.tools",
    "AgentConfig": "aisdk.contract.config",
    "Budget": "aisdk.contract.config",
    "Message": "aisdk.contract.messages",
    "Usage": "aisdk.contract.usage",
    "RunResult": "aisdk.contract.events",
    "build_agent": "aisdk.config_loader",
    "load_config": "aisdk.config_loader",
    "open_agent": "aisdk.config_loader",
    "PolicyConfig": "aisdk.contract.config",
    "PolicyRule": "aisdk.contract.config",
    "ToolSearchConfig": "aisdk.contract.config",
    "SessionConfig": "aisdk.contract.config",
    "ContextConfig": "aisdk.contract.config",
    "MemoryConfig": "aisdk.contract.config",
    "InstructionsConfig": "aisdk.contract.config",
    "SessionStore": "aisdk.ports.session",
    "SessionConflict": "aisdk.ports.session",
    "MemoryStore": "aisdk.ports.memory",
    "InMemorySessionStore": "aisdk.core.session",
    "InMemoryMemoryStore": "aisdk.core.memory",
    "FileSessionStore": "aisdk.adapters.filesession",
    "FileMemoryStore": "aisdk.adapters.filememory",
    "DurableConfig": "aisdk.contract.config",
    "RunCheckpoint": "aisdk.contract.durable",
    "RunStore": "aisdk.ports.runstore",
    "RunConflict": "aisdk.ports.runstore",
    "InMemoryRunStore": "aisdk.core.runstore",
    "FileRunStore": "aisdk.adapters.filerun",
}

__all__ = ["__version__", *sorted(_EXPORTS)]


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module 'aisdk' has no attribute {name!r}")
    return getattr(importlib.import_module(module), name)
