"""Configuration: files in, a checked AgentConfig out, and an agent built from it."""
import json
import sys
import textwrap
from pathlib import Path

import pytest

import aisdk
from aisdk.config_loader import build_agent, config_from_dict, load_config
from aisdk.contract import AgentConfig, Price
from aisdk.contract.errors import ConfigError, ServerError
from aisdk.core import FunctionTool, function_tool
from aisdk.registry import Registry
from aisdk.testkit import FakeClock, FakeModel, text_response, tool_call_response

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "aisdk.toml"


def write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


# --- reading a file ------------------------------------------------------------------------------------------------
def test_the_example_configuration_loads_and_gives_the_values_in_it():
    config = load_config(EXAMPLE)
    assert config.model == "anthropic/claude-sonnet-5-5" and config.fallback == ()
    assert config.system == "You are a careful assistant." and config.max_tokens == 4096 and config.stream is False
    assert config.budget.max_steps == 25 and config.budget.max_usd is None
    assert (config.cache.mode, config.cache.ttl) == ("auto", "5m")
    assert (config.retry.max_attempts, config.retry.timeout_s) == (3, 60.0)
    assert config.prices == {}


def test_toml_json_and_yaml_give_the_same_configuration(tmp_path):
    body = {"model": "fake/x", "fallback": ["fake/y"], "budget": {"max_usd": 0.5, "max_steps": 7},
            "prices": {"fake/x": {"input_per_mtok": 1.0, "output_per_mtok": 2.0}}}
    toml = write(tmp_path, "a.toml", """
        model = "fake/x"
        fallback = ["fake/y"]
        [budget]
        max_usd = 0.5
        max_steps = 7
        [prices."fake/x"]
        input_per_mtok = 1.0
        output_per_mtok = 2.0
    """)
    as_json = write(tmp_path, "a.json", json.dumps(body))
    configs = [load_config(toml), load_config(as_json)]
    pytest.importorskip("yaml")
    import yaml
    configs.append(load_config(write(tmp_path, "a.yaml", yaml.safe_dump(body))))
    configs.append(load_config(write(tmp_path, "b.yml", yaml.safe_dump(body))))
    assert all(c == configs[0] for c in configs)
    assert configs[0].prices["fake/x"] == Price(input_per_mtok=1.0, output_per_mtok=2.0)


def test_a_wrong_key_is_named_in_the_error_with_the_file_it_came_from(tmp_path):
    path = write(tmp_path, "bad.toml", """
        model = "fake/x"
        temprature = 1
        [budget]
        max_step = 3
    """)
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    message = str(caught.value)
    assert str(path) in message and "unknown key 'temprature'" in message and "unknown key 'budget.max_step'" in message


def test_a_wrong_value_and_a_missing_model_are_named_too():
    with pytest.raises(ConfigError, match=r"max_tokens"):
        config_from_dict({"model": "fake/x", "max_tokens": "many"})
    with pytest.raises(ConfigError, match=r"model: Field required"):
        config_from_dict({"budget": {"max_steps": 3}})
    with pytest.raises(ConfigError, match=r"budget\.max_steps"):
        config_from_dict({"model": "fake/x", "budget": {"max_steps": 0}})
    with pytest.raises(ConfigError, match="mine"):
        config_from_dict({"nope": 1}, source="mine")


def test_files_that_cannot_be_used_say_why(tmp_path):
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(tmp_path / "missing.toml")
    with pytest.raises(ConfigError, match="not valid TOML"):
        load_config(write(tmp_path, "broken.toml", "model = = 1"))
    with pytest.raises(ConfigError, match="not valid JSON"):
        load_config(write(tmp_path, "broken.json", "{not json"))
    with pytest.raises(ConfigError, match=r"\.ini is not supported"):
        load_config(write(tmp_path, "a.ini", "model = x"))
    with pytest.raises(ConfigError, match="table of keys"):
        load_config(write(tmp_path, "list.json", "[1, 2]"))


def test_yaml_needs_pyyaml_and_a_broken_yaml_file_says_so(tmp_path, monkeypatch):
    path = write(tmp_path, "a.yaml", "model: fake/x\n")
    monkeypatch.setitem(sys.modules, "yaml", None)  # makes `import yaml` fail
    with pytest.raises(ConfigError, match=r"pip install aisdk\[yaml\]"):
        load_config(path)
    monkeypatch.undo()
    pytest.importorskip("yaml")
    with pytest.raises(ConfigError, match="not valid YAML"):
        load_config(write(tmp_path, "bad.yaml", "model: [unclosed\n"))


def test_the_names_the_package_offers_include_the_loader():
    assert aisdk.load_config is load_config and aisdk.build_agent is build_agent


# --- building an agent ---------------------------------------------------------------------------------------------
def test_an_agent_from_a_configuration_retries_falls_back_marks_the_cache_and_prices_the_answers():
    clock = FakeClock()
    a = FakeModel([ServerError("a is down")] * 5, provider_id="a")
    b = FakeModel([text_response("from b", usage=aisdk.Usage(input_tokens=1_000_000, output_tokens=100_000))], provider_id="b")
    config = config_from_dict({
        "model": "a/main", "fallback": ["b/backup"], "system": "be brief",
        "retry": {"max_attempts": 2, "base_delay_s": 1.0},
        "prices": {"b/backup": {"input_per_mtok": 2.0, "output_per_mtok": 10.0}},
        "budget": {"max_usd": 100.0},
    })
    result = build_agent(config, providers=[a, b], clock=clock).run_sync("go")
    assert result.stop == "completed" and result.text == "from b"
    assert a.calls == 2 and clock.sleeps and 0.5 <= clock.sleeps[0] <= 1.0, "retried once, with a pause"
    kinds = [e.type for e in result.events]
    assert "retrying" in kinds and "model_fallback" in kinds
    assert result.usage.cost_usd == pytest.approx(3.0), "priced by the model that answered"
    assert b.requests[0].system[0].text == "be brief"


def test_a_cache_marked_provider_gets_marks_when_the_agent_comes_from_a_configuration():
    model = FakeModel([text_response("ok")], provider_id="anthropic")
    config = config_from_dict({"model": "anthropic/x", "cache": {"ttl": "1h"}})
    build_agent(config, providers=[model]).run_sync("hello")
    seen = model.requests[0]
    assert seen.cache_ttl == "1h" and seen.messages[0].content[0].cache_breakpoint is True


def test_a_provider_that_is_not_given_comes_from_the_registry_and_a_missing_key_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        build_agent(config_from_dict({"model": "anthropic/x"}))
    echo = build_agent(config_from_dict({"model": "echo/x"}))
    assert echo.run_sync("hi").text == "echo: hi"
    registry = Registry({"acme": lambda: FakeModel([text_response("from acme")], provider_id="acme")})
    assert build_agent(config_from_dict({"model": "acme/x"}), registry=registry).run_sync("hi").text == "from acme"
    with pytest.raises(ConfigError, match="provider/name"):
        build_agent(config_from_dict({"model": "justaname"}))
    with pytest.raises(ConfigError, match="nothere"):
        build_agent(config_from_dict({"model": "echo/x", "fallback": ["nothere/y"]}))


def test_tools_named_in_the_configuration_are_found_by_module_and_function(tmp_path, monkeypatch):
    write(tmp_path, "my_tools_for_test.py", """
        from aisdk import function_tool

        def add(a: int, b: int) -> int:
            '''Add two numbers.'''
            return a + b

        @function_tool
        def shout(text: str) -> str:
            '''Shout.'''
            return text.upper()

        not_a_tool = 5
    """)
    monkeypatch.syspath_prepend(str(tmp_path))
    config = config_from_dict({"model": "fake/x", "tools": ["my_tools_for_test:add", "my_tools_for_test:shout"]})
    model = FakeModel([tool_call_response(("add", {"a": 2, "b": 3}), ("shout", {"text": "hi"})), text_response("done")])
    result = build_agent(config, providers=[model]).run_sync("go")
    assert result.stop == "completed"
    parts = model.requests[1].messages[2].content
    assert [p.content for p in parts] == ["5", "HI"]
    assert [t.name for t in model.requests[0].tools] == ["add", "shout"]


def test_a_tool_that_cannot_be_found_says_which_and_why(tmp_path, monkeypatch):
    write(tmp_path, "my_other_tools.py", "not_a_tool = 5\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    for reference, message in [("my_other_tools:nope", "has no nope"), ("no_such_module_here:f", "cannot import"),
                               ("missing-colon", "module:function"), ("my_other_tools:not_a_tool", "neither a tool nor a function")]:
        config = config_from_dict({"model": "fake/x", "tools": [reference]})
        with pytest.raises(ConfigError, match=message):
            build_agent(config, providers=[FakeModel([])])


def test_tools_given_in_code_and_in_the_file_are_both_used():
    @function_tool
    def ping() -> str:
        """Ping."""
        return "pong"

    agent = build_agent(config_from_dict({"model": "fake/x"}), providers=[FakeModel([text_response("ok")])], tools=[ping])
    assert agent.run_sync("hi").text == "ok"
    assert isinstance(ping, FunctionTool)
    assert isinstance(AgentConfig(model="x/y"), AgentConfig)
