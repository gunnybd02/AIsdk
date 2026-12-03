"""The request a model receives and the response it gives, as the rest of the SDK sees them."""
from typing import Any, Literal, Optional

from pydantic import Field

from aisdk.contract.messages import Frozen, Message, Part, TextPart, ToolCallPart
from aisdk.contract.usage import Usage

StopReason = Literal["end_turn", "tool_use", "max_tokens", "other"]


def split_model(model: str) -> tuple[str, str]:
    """Split ``provider/name`` into ``(provider, name)``. A string with no slash has an empty provider."""
    provider, sep, name = model.partition("/")
    return (provider, name) if sep else ("", model)


class ToolSpec(Frozen):
    """What the model is told about a tool."""

    name: str
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    cache_breakpoint: bool = False


class ModelRequest(Frozen):
    """One call to a model. ``model`` is ``provider/name``."""

    model: str
    messages: tuple[Message, ...]
    system: tuple[TextPart, ...] = ()
    tools: tuple[ToolSpec, ...] = ()
    max_tokens: int = Field(default=4096, gt=0)
    temperature: Optional[float] = None
    cache_key: Optional[str] = None
    cache_ttl: Optional[Literal["5m", "1h"]] = None
    stream: bool = False
    extra: dict[str, Any] = Field(default_factory=dict)
    tool_choice: Optional[str] = None
    """Which tool the model must call: None (the provider's default), ``auto``, ``any`` (some tool), ``none``, or a tool's name."""
    response_format: Optional[dict[str, Any]] = None
    """Ask for JSON that fits a schema, where the provider can: ``{"name": ..., "schema": {...}}``. Adapters that cannot ignore it."""


class ModelResponse(Frozen):
    """What a model answered: text and tool calls in order, why it stopped, and what it used."""

    model: str
    content: tuple[Part, ...] = ()
    stop_reason: StopReason = "end_turn"
    usage: Usage = Field(default_factory=Usage)
    raw_id: Optional[str] = None
    extra: dict[str, Any] = Field(default_factory=dict)
    """Data the provider returned that must travel with the answer: it is copied into the assistant message (see
    ``Message.extra``). ``served_by`` names who answered when the provider routes between several."""

    @property
    def text(self) -> str:
        """The text parts joined, in order."""
        return "".join(p.text for p in self.content if isinstance(p, TextPart))

    @property
    def tool_calls(self) -> tuple[ToolCallPart, ...]:
        """The tool calls, in the order the model made them."""
        return tuple(p for p in self.content if isinstance(p, ToolCallPart))


class StreamChunk(Frozen):
    """A piece of a streamed answer. The last chunk is ``done`` and carries the whole response."""

    type: Literal["text_delta", "tool_call_delta", "done"]
    text: Optional[str] = None
    index: Optional[int] = None
    call_id: Optional[str] = None
    name: Optional[str] = None
    arguments_delta: Optional[str] = None
    response: Optional[ModelResponse] = None
