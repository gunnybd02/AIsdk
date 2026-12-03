"""The gateway's configuration and ledger line: safe defaults, early errors, no key in the file, and an additive contract."""
import json

import pytest

from aisdk.config_loader import gateway_config_from_dict, load_gateway_config
from aisdk.contract import GatewayCacheConfig, GatewayCall, GatewayConfig, GatewayRoute, export_schemas
from aisdk.contract.errors import ConfigError


def test_the_defaults_listen_on_the_loopback_keep_no_key_and_mark_the_cache_automatically():
    config = GatewayConfig()
    assert (config.host, config.port, config.allow_remote) == ("127.0.0.1", 8787, False)
    assert config.upstream == "https://openrouter.ai/api" and config.key_env == ("OPENROUTER_API_KEY", "OPENROUTERKEY1")
    assert config.cache == GatewayCacheConfig(marks="auto", key=False, ttl="5m")
    assert config.max_usd is None and config.routes == () and config.ledger == ".aisdk/gateway.jsonl"


def test_a_route_needs_a_match_and_at_least_one_host_and_keeps_its_order():
    route = GatewayRoute(match="deepseek/", hosts=("deepinfra/fp8", "sail-research/fp4/us"))
    assert route.hosts == ("deepinfra/fp8", "sail-research/fp4/us") and route.fallbacks is False
    for bad in ({"match": "", "hosts": ["a"]}, {"match": "x", "hosts": []}, {"match": "x", "hosts": [" "]}):
        with pytest.raises(ConfigError):
            gateway_config_from_dict({"routes": [bad]})


@pytest.mark.parametrize("listen", ["0.0.0.0:8787", "192.168.1.5:80", "example.com:443"])
def test_listening_beyond_this_machine_needs_allow_remote(listen):
    with pytest.raises(ConfigError, match="allow_remote"):
        gateway_config_from_dict({"listen": listen})
    assert gateway_config_from_dict({"listen": listen, "allow_remote": True}).listen == listen


@pytest.mark.parametrize("listen", ["127.0.0.1:0", "localhost:9000", "[::1]:8787", "127.0.0.2:1"])
def test_loopback_addresses_are_fine(listen):
    assert gateway_config_from_dict({"listen": listen}).listen == listen


@pytest.mark.parametrize("data", [{"listen": "8787"}, {"listen": "127.0.0.1:port"}, {"listen": "127.0.0.1:70000"},
                                  {"upstream": "openrouter.ai"}, {"max_usd": 0}, {"timeout_s": -1}, {"route": []},
                                  {"cache": {"marks": "always"}}])
def test_wrong_values_and_unknown_keys_fail_early_with_their_name(data):
    with pytest.raises(ConfigError) as failed:
        gateway_config_from_dict(data)
    assert next(iter(data)) in str(failed.value)


@pytest.mark.parametrize("name", ["api_key", "API-KEY", "token", "authorization", "key"])
def test_a_key_in_the_file_is_refused_with_a_hint_and_its_value_is_never_echoed(name):
    with pytest.raises(ConfigError) as failed:
        gateway_config_from_dict({name: "sk-or-v1-secretsecretsecret"})
    assert "key_env" in str(failed.value) and "secretsecret" not in str(failed.value)


def test_a_toml_file_with_routes_and_a_budget_loads(tmp_path):
    path = tmp_path / "gateway.toml"
    path.write_text('listen = "127.0.0.1:9100"\nmax_usd = 2.5\nupstream = "https://openrouter.ai/api/"\n'
                    '[cache]\nkey = true\n[[routes]]\nmatch = "deepseek/"\nhosts = ["deepinfra/fp8", "sail-research/fp4/us"]\n'
                    '[[routes]]\nmatch = "claude"\nhosts = ["anthropic"]\nfallbacks = true\n', encoding="utf-8")
    config = load_gateway_config(path)
    assert config.port == 9100 and config.max_usd == 2.5 and config.upstream == "https://openrouter.ai/api" and config.cache.key
    assert [r.match for r in config.routes] == ["deepseek/", "claude"] and config.routes[1].fallbacks
    with pytest.raises(ConfigError, match="cannot read"):
        load_gateway_config(tmp_path / "missing.toml")


def test_a_ledger_line_round_trips_through_json_and_knows_when_the_host_changed():
    call = GatewayCall(ts=1.5, wire="anthropic", path="/v1/messages", model="deepseek/x", route="deepseek/", host="DeepInfra",
                       previous_host="Sail Research", status=200, stream=True, input_tokens=12000, cache_read_tokens=11000,
                       output_tokens=40, cost_usd=0.0002, ttfb_s=0.6, seconds=1.2, marks_added=0)
    again = GatewayCall.model_validate(json.loads(call.model_dump_json()))
    assert again == call and again.host_changed
    assert not GatewayCall(ts=0, wire="openai", path="/v1/chat/completions", status=200, host="A", previous_host="A").host_changed
    assert not GatewayCall(ts=0, wire="other", path="/v1/models", status=200).host_changed
    refused = GatewayCall(ts=0, wire="openai", path="/v1/chat/completions", status=400, refused="budget")
    assert refused.refused == "budget" and refused.cost_usd is None
    with pytest.raises(ValueError):
        GatewayCall(ts=0, wire="grpc", path="/", status=200)


def test_the_new_types_are_in_the_exported_schemas():
    schemas = export_schemas()
    for name in ("GatewayConfig", "GatewayRoute", "GatewayCacheConfig", "GatewayCall"):
        assert name in schemas
    assert set(schemas["GatewayCall"]["properties"]) >= {"host", "cost_usd", "refused", "previous_host"}
