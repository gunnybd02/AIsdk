"""Finds a provider by name. This is where the names in a configuration (``anthropic/...``) meet the adapters.

The core never imports an adapter; this module does, on demand, so an adapter is loaded only when a configuration asks
for it. Order of lookup: factories given by the caller, then the built-in ones, then the ones other packages register
under the entry point group ``aisdk.providers`` (the entry point is named after the provider and loads a function that
takes no argument and returns a ``ModelProvider``).
"""
from importlib import metadata
from typing import Any, AsyncIterator, Callable, Iterable, Mapping, Optional

from aisdk.contract import ModelRequest, ModelResponse, StreamChunk, TextPart, Usage
from aisdk.contract.errors import ConfigError
from aisdk.ports.model import ModelProvider

ENTRY_POINT_GROUP = "aisdk.providers"
Factory = Callable[[], ModelProvider]


def _anthropic() -> ModelProvider:
    from aisdk.adapters.anthropic import AnthropicProvider

    return AnthropicProvider()


class EchoModel:
    """A model that repeats the last user message. No script, no key, no network: to try the SDK before any provider.

    Token counts are a rough guess (a token is about four characters), enough to see usage and cost move.
    """

    provider_id = "echo"

    @staticmethod
    def _tokens(text: str) -> int:
        return max(1, len(text) // 4)

    def _answer(self, request: ModelRequest) -> ModelResponse:
        last = next((m.text for m in reversed(request.messages) if m.role == "user" and m.text), "")
        text = f"echo: {last}"
        seen = sum(self._tokens(m.text) for m in request.messages if m.text)
        return ModelResponse(model=request.model, content=(TextPart(text=text),), stop_reason="end_turn",
                             usage=Usage(input_tokens=seen, output_tokens=self._tokens(text)))

    async def complete(self, request: ModelRequest) -> ModelResponse:
        return self._answer(request)

    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamChunk]:
        response = self._answer(request)
        for word in response.text.split(" "):
            yield StreamChunk(type="text_delta", text=word if word.startswith("echo:") else f" {word}")
        yield StreamChunk(type="done", response=response)


def _echo() -> ModelProvider:
    return EchoModel()


BUILTIN: Mapping[str, Factory] = {"anthropic": _anthropic, "echo": _echo}


def _installed_entry_points() -> Iterable[Any]:
    return metadata.entry_points(group=ENTRY_POINT_GROUP)


class Registry:
    """Makes providers by name.

    Args:
        factories: ``{provider name: function that makes the provider}``, which win over everything else.
        entry_points: where to find the entry points; a test gives its own. By default, the installed packages.
    """

    def __init__(self, factories: Optional[Mapping[str, Factory]] = None,
                 entry_points: Optional[Callable[[], Iterable[Any]]] = None) -> None:
        self._given = dict(factories or {})
        self._entry_points = entry_points or _installed_entry_points

    def _discovered(self) -> dict[str, Any]:
        return {ep.name: ep for ep in self._entry_points()}

    def names(self) -> list[str]:
        """Every provider name that can be made, sorted."""
        return sorted({*self._given, *BUILTIN, *self._discovered()})

    def create(self, name: str) -> ModelProvider:
        """Make the provider with this name; raise ``ConfigError`` that says what is available when there is none."""
        factory = self._given.get(name) or BUILTIN.get(name)
        if factory is None:
            entry = self._discovered().get(name)
            if entry is None:
                raise ConfigError(
                    f"no adapter is installed for the provider {name!r}. Available: {', '.join(self.names())}. "
                    f"Another package can add one by registering it under the entry point group {ENTRY_POINT_GROUP!r}.")
            try:
                factory = entry.load()
            except Exception as e:
                raise ConfigError(f"the adapter {name!r} could not be loaded: {type(e).__name__}: {e}") from e
        provider = factory()
        if getattr(provider, "provider_id", None) != name:
            raise ConfigError(f"the adapter registered as {name!r} says its provider_id is "
                              f"{getattr(provider, 'provider_id', None)!r}")
        return provider
