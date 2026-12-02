"""The registry: a provider by name, from the caller, the built-in ones, or another package."""
import pytest

from aisdk.adapters.anthropic import AnthropicProvider
from aisdk.contract.errors import ConfigError
from aisdk.registry import ENTRY_POINT_GROUP, Registry
from aisdk.registry import EchoModel
from aisdk.testkit import FakeModel, text_response


class EntryPoint:
    """What ``importlib.metadata`` gives for a registered adapter: a name and a way to load it."""

    def __init__(self, name, loaded=None, error=None):
        self.name, self._loaded, self._error = name, loaded, error

    def load(self):
        if self._error:
            raise self._error
        return self._loaded


def registry(*entry_points, **given):
    return Registry(given or None, entry_points=lambda: list(entry_points))


def test_the_built_in_providers_are_made_by_name(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    r = registry()
    assert isinstance(r.create("anthropic"), AnthropicProvider)
    assert isinstance(r.create("echo"), EchoModel)
    assert r.names() == ["anthropic", "echo", "openai", "openrouter"]


def test_a_provider_that_another_package_registers_is_found_and_made():
    r = registry(EntryPoint("acme", lambda: FakeModel([text_response("hi")], provider_id="acme")))
    provider = r.create("acme")
    assert provider.provider_id == "acme"
    assert r.names() == ["acme", "anthropic", "echo", "openai", "openrouter"]


def test_the_caller_wins_over_the_built_in_ones_and_the_built_in_ones_win_over_other_packages(monkeypatch):
    mine = FakeModel([], provider_id="echo")
    r = registry(EntryPoint("echo", lambda: FakeModel([], provider_id="echo")), echo=lambda: mine)
    assert r.create("echo") is mine
    other = FakeModel([], provider_id="anthropic")
    r = registry(EntryPoint("anthropic", lambda: other))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    assert isinstance(r.create("anthropic"), AnthropicProvider), "a package cannot take over a built-in name"


def test_a_name_nobody_provides_says_what_is_available_and_how_to_add_one():
    with pytest.raises(ConfigError) as caught:
        registry().create("xyz")
    message = str(caught.value)
    assert "'xyz'" in message and "anthropic, echo" in message and ENTRY_POINT_GROUP in message


def test_an_adapter_that_fails_to_load_or_names_itself_wrongly_is_refused():
    with pytest.raises(ConfigError, match="could not be loaded: ImportError: no module"):
        registry(EntryPoint("broken", error=ImportError("no module"))).create("broken")
    with pytest.raises(ConfigError, match="provider_id is 'other'"):
        registry(EntryPoint("acme", lambda: FakeModel([], provider_id="other"))).create("acme")


def test_the_real_discovery_of_installed_packages_does_not_fail():
    names = Registry().names()
    assert "anthropic" in names and "echo" in names
