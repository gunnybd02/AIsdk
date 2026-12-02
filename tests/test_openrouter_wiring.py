"""A configuration that names openrouter builds the right provider with the right options, and a key never comes from a file."""
import asyncio
import json
import textwrap

import pytest

from aisdk.adapters import openai_compat
from aisdk.adapters.anthropic import HttpResponse
from aisdk.config_loader import build_agent, config_from_dict, load_config
from aisdk.contract.errors import ConfigError
from aisdk.registry import Registry

ANSWER = {"id": "g1", "provider": "Sail Research", "choices": [{"index": 0, "finish_reason": "stop", "message": {
    "role": "assistant", "content": "3", "reasoning_details": [{"type": "reasoning.text", "text": "t", "index": 0}]}}],
    "usage": {"prompt_tokens": 5, "completion_tokens": 1}}


class Sent:
    """Stands in for the network: keeps what was sent and answers with ANSWER."""

    def __init__(self):
        self.calls = []

    async def post(self, url, headers, body, timeout):
        self.calls.append({"url": url, "headers": dict(headers), "body": json.loads(body), "timeout": timeout})
        return HttpResponse(status=200, headers={}, body=json.dumps(ANSWER).encode())


@pytest.fixture
def net(monkeypatch):
    sent = Sent()
    monkeypatch.setattr(openai_compat, "UrllibTransport", lambda: sent)
    for name in ("OPENROUTER_API_KEY", "OPENROUTERKEY1", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return sent


def run(coro):
    return asyncio.run(coro)


MODEL = "openrouter/deepseek/deepseek-v4.1-flash-1017"
PIN = {"only": ["sail-research/fp4/us"], "allow_fallbacks": False, "reasoning": True}


def agent(monkeypatch, **extra):
    monkeypatch.setenv("OPENROUTER_API_KEY", "proxy-injected")
    return build_agent(config_from_dict({"model": MODEL, "provider_options": {"openrouter": PIN}, **extra}))


def test_a_configuration_builds_an_agent_that_calls_openrouter_with_the_pinned_host_and_reasoning(net, monkeypatch):
    result = run(agent(monkeypatch).run("How many r's are in strawberry?"))
    call = net.calls[0]
    assert call["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert call["headers"]["authorization"] == "Bearer proxy-injected"
    assert call["body"]["model"] == "deepseek/deepseek-v4.1-flash-1017"
    assert call["body"]["provider"] == {"only": ["sail-research/fp4/us"], "allow_fallbacks": False}
    assert call["body"]["reasoning"] == {"enabled": True}
    assert result.text == "3" and result.messages[-1].extra["served_by"] == "Sail Research"


def test_the_key_can_come_from_either_variable_and_the_first_one_wins(net, monkeypatch):
    monkeypatch.setenv("OPENROUTERKEY1", "second")
    run(build_agent(config_from_dict({"model": MODEL})).run("a"))
    assert net.calls[-1]["headers"]["authorization"] == "Bearer second"
    monkeypatch.setenv("OPENROUTER_API_KEY", "first")
    run(build_agent(config_from_dict({"model": MODEL})).run("a"))
    assert net.calls[-1]["headers"]["authorization"] == "Bearer first"


def test_a_missing_key_is_a_clear_error_when_the_agent_is_built_not_in_the_middle_of_a_run(net):
    with pytest.raises(ConfigError, match="no API key for OpenRouter.*OPENROUTER_API_KEY or OPENROUTERKEY1"):
        build_agent(config_from_dict({"model": MODEL}))
    assert net.calls == []


def test_a_key_in_the_configuration_is_refused_so_it_never_lands_in_a_committed_file(net, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    with pytest.raises(ConfigError, match="may not hold an api_key: set OPENROUTER_API_KEY or OPENROUTERKEY1"):
        build_agent(config_from_dict({"model": MODEL, "provider_options": {"openrouter": {"api_key": "sk-nope"}}}))


def test_options_for_a_provider_no_model_uses_or_a_provider_that_takes_none_are_errors(net, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    with pytest.raises(ConfigError, match="names openrouter, but no model of the configuration uses it"):
        build_agent(config_from_dict({"model": "echo/demo", "provider_options": {"openrouter": PIN}}))
    with pytest.raises(ConfigError, match="'echo' takes no options"):
        build_agent(config_from_dict({"model": "echo/demo", "provider_options": {"echo": {"x": 1}}}))


def test_a_misspelt_option_is_refused_with_the_list_of_real_ones(net, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    with pytest.raises(ConfigError, match="unknown option for OpenRouter: allow_fallback"):
        build_agent(config_from_dict({"model": MODEL, "provider_options": {"openrouter": {"allow_fallback": False}}}))


def test_base_url_headers_and_timeout_are_settings_of_the_adapter_not_request_options(net, monkeypatch):
    options = {"base_url": "https://proxy.example/v1/", "headers": {"X-Title": "demo"}, "timeout_s": 9, "reasoning": True}
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    run(build_agent(config_from_dict({"model": MODEL, "provider_options": {"openrouter": options}})).run("hi"))
    call = net.calls[0]
    assert call["url"] == "https://proxy.example/v1/chat/completions" and call["headers"]["X-Title"] == "demo"
    assert call["timeout"] == 9 and "base_url" not in call["body"] and "headers" not in call["body"]


def test_openai_is_a_preset_too_and_does_not_get_openrouter_fields(net, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    run(build_agent(config_from_dict({"model": "openai/some-model"})).run("hi"))
    call = net.calls[0]
    assert call["url"] == "https://api.openai.com/v1/chat/completions" and "usage" not in call["body"]


def test_a_toml_file_with_a_provider_options_table_builds_the_same_thing(net, monkeypatch, tmp_path):
    path = tmp_path / "aisdk.toml"
    path.write_text(textwrap.dedent(f"""
        model = "{MODEL}"
        fallback = ["openrouter/other/model"]
        [provider_options.openrouter]
        only = ["deepinfra/fp8"]
        allow_fallbacks = false
        reasoning = true
    """), encoding="utf-8")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    run(build_agent(load_config(path)).run("hi"))
    assert net.calls[0]["body"]["provider"] == {"only": ["deepinfra/fp8"], "allow_fallbacks": False}


def test_the_registry_makes_the_presets_by_name_with_and_without_options(net, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    registry = Registry(entry_points=lambda: [])
    assert registry.create("openrouter").provider_id == "openrouter"
    assert registry.create("openrouter", {"only": ["a/b"]}).provider_id == "openrouter"
    assert {"openrouter", "openai"} <= set(registry.names())


def test_an_old_configuration_without_provider_options_builds_exactly_as_before():
    agent = build_agent(config_from_dict({"model": "echo/demo"}))
    assert run(agent.run("hi")).text == "echo: hi"
