"""The model port."""
from typing import AsyncIterator, Protocol, runtime_checkable

from aisdk.contract.model import ModelRequest, ModelResponse, StreamChunk


@runtime_checkable
class ModelProvider(Protocol):
    """A source of model answers.

    ``provider_id`` is the first part of a model string: ``anthropic`` for ``anthropic/claude-x``. The request carries
    the whole string; the provider takes its own name part. Errors are the ``ModelError`` classes of the contract, so
    a retry or a fallback can tell what happened without knowing the provider.
    """

    provider_id: str

    async def complete(self, request: ModelRequest) -> ModelResponse:
        """Answer one request in full."""
        ...

    def stream(self, request: ModelRequest) -> AsyncIterator[StreamChunk]:
        """Answer one request in pieces. Text and tool call deltas come first, then one ``done`` chunk with the whole response."""
        ...
