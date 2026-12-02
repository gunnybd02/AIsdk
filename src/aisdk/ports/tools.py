"""The tool port."""
from typing import Any, Protocol, runtime_checkable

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
class Closable(Protocol):
    """A tool that holds something (a process, a connection) and must be told when its run is cancelled."""

    async def cleanup(self) -> None:
        """Release what the tool holds. Called once when a run is cancelled while the tool is running."""
        ...
