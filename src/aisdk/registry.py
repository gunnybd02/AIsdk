"""Finds a provider by name. This is where the names in a configuration (``anthropic/...``) meet the adapters.

The core never imports an adapter; this module does, on demand, so an adapter is loaded only when a configuration asks
for it. Order of lookup: factories given by the caller, then the built-in ones, then the ones other packages register
under the entry point group ``aisdk.providers`` (the entry point is named after the provider and loads a function that
takes no argument and returns a ``ModelProvider``; a factory that takes one argument gets the provider's options from the
configuration, ``AgentConfig.provider_options``).
"""
import inspect
from importlib import metadata
from typing import Any, AsyncIterator, Callable, Iterable, Mapping, Optional

from aisdk.contract import ModelRequest, ModelResponse, StreamChunk, TextPart, Usage
from aisdk.contract.errors import ConfigError
from aisdk.ports.model import ModelProvider

ENTRY_POINT_GROUP = "aisdk.providers"
Factory = Callable[..., ModelProvider]
OPENROUTER_KEYS = ("OPENROUTER_API_KEY", "OPENROUTERKEY1")


def _anthropic() -> ModelProvider:
    from aisdk.adapters.anthropic import AnthropicProvider

    return AnthropicProvider()


def _compatible(provider_id: str, base_url: str, keys: tuple[str, ...], options: Optional[Mapping[str, Any]]) -> ModelProvider:
    """OpenRouter and OpenAI: the options of the configuration are split into the adapter's own settings and the request options.

    A key never comes from the configuration (a file that is committed must not hold one): only from the environment.
    """
    from aisdk.adapters.openai_compat import OpenAICompatProvider

    rest = dict(options or {})
    if "api_key" in rest:
        raise ConfigError(f"provider_options for {provider_id!r} may not hold an api_key: set {' or '.join(keys)} in the "
                          "environment instead, so the key never lands in a file")
    own = {name: rest.pop(name) for name in ("base_url", "headers", "timeout_s") if name in rest}
    return OpenAICompatProvider(provider_id, api_key_env=keys, options=rest, **own)


def _openrouter(options: Optional[Mapping[str, Any]] = None) -> ModelProvider:
    from aisdk.adapters.openai_compat import OPENROUTER_URL

    return _compatible("openrouter", OPENROUTER_URL, OPENROUTER_KEYS, {"base_url": OPENROUTER_URL, **(options or {})})


def _openai(options: Optional[Mapping[str, Any]] = None) -> ModelProvider:
    from aisdk.adapters.openai_compat import OPENAI_URL

    return _compatible("openai", OPENAI_URL, ("OPENAI_API_KEY",), {"base_url": OPENAI_URL, **(options or {})})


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


BUILTIN: Mapping[str, Factory] = {"anthropic": _anthropic, "echo": _echo, "openrouter": _openrouter, "openai": _openai}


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

    def create(self, name: str, options: Optional[Mapping[str, Any]] = None) -> ModelProvider:
        """Make the provider with this name; raise ``ConfigError`` that says what is available when there is none.

        ``options`` are the provider's options from the configuration. A factory that takes no argument and is given options
        is an error: options that nothing reads would be a typo that never shows."""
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
        if options:
            if not inspect.signature(factory).parameters:
                raise ConfigError(f"the provider {name!r} takes no options, but the configuration gives some: {', '.join(options)}")
            provider = factory(dict(options))
        else:
            provider = factory()
        if getattr(provider, "provider_id", None) != name:
            raise ConfigError(f"the adapter registered as {name!r} says its provider_id is "
                              f"{getattr(provider, 'provider_id', None)!r}")
        return provider
