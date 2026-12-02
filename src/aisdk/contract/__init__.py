"""The contract: immutable data types that cross every boundary of the SDK.

This package imports nothing else from ``aisdk``. The JSON Schema in ``export_schemas`` is generated from these types,
so data written by one version stays readable without the SDK.
"""
from typing import Any

from pydantic import BaseModel, TypeAdapter

from aisdk.contract import errors
from aisdk.contract.config import (
    AgentConfig, Budget, CacheConfig, McpServerConfig, PolicyConfig, PolicyRule, RetryConfig, ToolSearchConfig,
)
from aisdk.contract.events import (
    ApprovalDecided, ApprovalRequested, BudgetExceeded, Event, EventBase, ModelFallback, ModelRequested,
    ModelResponded, PolicyDecided, Retrying, RunFinished, RunResult, RunStarted, TextDelta, ToolCallDelta,
    ToolRequested, ToolReturned,
)
from aisdk.contract.messages import Frozen, Message, Part, TextPart, ToolCallPart, ToolResultPart
from aisdk.contract.model import ModelRequest, ModelResponse, StopReason, StreamChunk, ToolSpec, split_model
from aisdk.contract.usage import Price, Usage

__all__ = [
    "errors", "AgentConfig", "Budget", "CacheConfig", "RetryConfig", "BudgetExceeded", "Event", "EventBase",
    "ModelFallback", "ModelRequested", "ModelResponded", "Retrying", "RunFinished", "RunResult", "RunStarted",
    "TextDelta", "ToolCallDelta", "ToolRequested", "ToolReturned", "Frozen", "Message", "Part", "TextPart",
    "ToolCallPart", "ToolResultPart", "ModelRequest", "ModelResponse", "StopReason", "StreamChunk", "ToolSpec",
    "split_model", "Price", "Usage", "export_schemas", "ApprovalDecided", "ApprovalRequested", "PolicyDecided",
    "McpServerConfig", "PolicyConfig", "PolicyRule", "ToolSearchConfig",
]

_MODELS: tuple[type[BaseModel], ...] = (
    AgentConfig, Budget, CacheConfig, RetryConfig, Message, TextPart, ToolCallPart, ToolResultPart, ModelRequest,
    ModelResponse, StreamChunk, ToolSpec, Usage, Price, RunResult, RunStarted, ModelRequested, TextDelta,
    ToolCallDelta, ModelResponded, Retrying, ModelFallback, ToolRequested, ToolReturned, BudgetExceeded, RunFinished,
    PolicyRule, PolicyConfig, McpServerConfig, ToolSearchConfig, PolicyDecided, ApprovalRequested, ApprovalDecided,
)


def export_schemas() -> dict[str, dict[str, Any]]:
    """JSON Schema of every contract type, by name. The result is the same on every call."""
    schemas: dict[str, dict[str, Any]] = {m.__name__: m.model_json_schema() for m in _MODELS}
    schemas["Part"] = TypeAdapter(Part).json_schema()
    schemas["Event"] = TypeAdapter(Event).json_schema()
    return dict(sorted(schemas.items()))
