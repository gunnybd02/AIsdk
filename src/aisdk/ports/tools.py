"""The tool port."""
from typing import Any, Protocol, Sequence, runtime_checkable

from aisdk.contract.messages import Message
from aisdk.contract.model import ToolSpec


@runtime_checkable
class Tool(Protocol):
    """Something the model can ask to run."""

    @property
    def spec(self) -> ToolSpec:
        """Name, description and input schema, as the model sees them."""
        ...

    async def call(self, arguments: dict[str, Any]) -> str:
        """Run the tool. Return text for the model. Raise ``ToolError`` for a failure the model can read."""
        ...


@runtime_checkable
class ToolSelector(Protocol):
    """Chooses which tool descriptions the model is shown on each call.

    It sees the conversation so far and nothing else, so the choice is a function of the messages: a run that is
    replayed or resumed from its messages shows the model the same tools.
    """

    def visible(self, messages: Sequence[Message]) -> tuple[ToolSpec, ...]:
        """The tools to send with the next model call, in the order to send them."""
        ...


@runtime_checkable
class Closable(Protocol):
    """A tool that holds something (a process, a connection) and must be told when its run is cancelled."""

    async def cleanup(self) -> None:
        """Release what the tool holds. Called once when a run is cancelled while the tool is running."""
        ...
