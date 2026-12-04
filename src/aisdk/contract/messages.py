"""Messages: the data that goes to and comes from a model.

Every contract type derives from ``Frozen``: immutable, and unknown fields are rejected. A message is a role and a
tuple of parts. Tool results travel in a ``user`` message, as parts, so there are only two roles.
"""
from typing import TYPE_CHECKING, Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field


class Frozen(BaseModel):
    """Base of every contract type: immutable, no unknown fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class TextPart(Frozen):
    """A piece of text. ``cache_breakpoint`` asks the provider adapter to end a cacheable prefix here."""

    type: Literal["text"] = "text"
    text: str
    cache_breakpoint: bool = False


class ToolCallPart(Frozen):
    """The model asks to run a tool."""

    type: Literal["tool_call"] = "tool_call"
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolResultPart(Frozen):
    """What a tool returned. An error is a result with ``is_error`` set, so the model can read it and recover."""

    type: Literal["tool_result"] = "tool_result"
    call_id: str
    content: str
    is_error: bool = False
    cache_breakpoint: bool = False


Part = Annotated[Union[TextPart, ToolCallPart, ToolResultPart], Field(discriminator="type")]


class HasParts:
    """Reads the parts of a message or of a model's answer. Not a model: it adds no field and no schema."""

    if TYPE_CHECKING:
        content: tuple[Part, ...]

    @property
    def text(self) -> str:
        """The text parts joined, in order."""
        return "".join(p.text for p in self.content if isinstance(p, TextPart))

    @property
    def tool_calls(self) -> tuple[ToolCallPart, ...]:
        """The tool calls, in the order the model made them."""
        return tuple(p for p in self.content if isinstance(p, ToolCallPart))


class Message(Frozen, HasParts):
    """One turn of the conversation."""

    role: Literal["user", "assistant"]
    content: tuple[Part, ...]
    extra: dict[str, Any] = Field(default_factory=dict)
    """Data a provider wants back, unmodified, on the next call (for example ``reasoning_details``). The SDK never reads it."""

    @classmethod
    def user(cls, text: str) -> "Message":
        """A user message made of one text part."""
        return cls(role="user", content=(TextPart(text=text),))

    @classmethod
    def assistant(cls, text: str) -> "Message":
        """An assistant message made of one text part."""
        return cls(role="assistant", content=(TextPart(text=text),))
