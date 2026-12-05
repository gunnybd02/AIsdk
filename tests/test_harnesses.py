"""The harness descriptions, offline: each points its harness at the gateway with a placeholder key and no permission bypass,
and a run's numbers come from the gateway's ledger whatever the harness."""
import json
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import cc_replay as cr  # noqa: E402
import harness_replay as hr  # noqa: E402
import harnesses as hs  # noqa: E402

from aisdk.contract import GatewayCall  # noqa: E402

BASE = "http://127.0.0.1:8787"
BYPASS = ("dangerously", "bypassPermissions", "danger-full-access", "--yolo")


def test_three_harnesses_speak_the_three_wire_formats():
    assert {name: h.wire for name, h in hs.HARNESSES.items()} == {"claude-code": "anthropic", "codex": "responses", "dsh": "openai"}
    assert hs.HARNESSES["codex"].version == hs.CODEX_VERSION and hs.HARNESSES["dsh"].version == hs.DSH_VERSION


def test_codex_is_pointed_at_the_gateway_s_responses_endpoint_with_a_placeholder_key(tmp_path):
    env = hs.HARNESSES["codex"].prepare(tmp_path, BASE, "openai/gpt-6-luna", "low")
    config = tomllib.loads((tmp_path / "config.toml").read_text())
    provider = config["model_providers"]["aisdk"]
    assert (config["model"], config["model_provider"], config["model_reasoning_effort"]) == ("openai/gpt-6-luna", "aisdk", "low")
    assert (provider["base_url"], provider["wire_api"], provider["env_key"]) == (BASE + "/v1", "responses", hs.KEY_ENV)
    assert config["approval_policy"] == "never" and config["sandbox_mode"] == "workspace-write"
    assert config["sandbox_workspace_write"] == {"network_access": True}, "the tests start servers on 127.0.0.1"
    assert provider["stream_max_retries"] == hs.STREAM_RETRIES == 20, "flex's empty refusals under load need more than 5 retries"
    assert env == {"CODEX_HOME": str(tmp_path), hs.KEY_ENV: cr.PLACEHOLDER}
    hs.HARNESSES["codex"].prepare(tmp_path / "b", BASE, "m", None)
    assert "model_reasoning_effort" not in tomllib.loads((tmp_path / "b" / "config.toml").read_text())


def test_the_deepseek_harness_gets_a_headless_profile_whose_model_route_is_the_gateway(tmp_path):
    env = hs.HARNESSES["dsh"].prepare(tmp_path, BASE, "deepseek/deepseek-v4.1-flash-1017", None)
    profile = tmp_path / "profiles" / "headless"
    patch = json.loads((profile / "cordis.patch.yml").read_text())
    route = next(p for p in patch if p["id"] == "llm-pi-ai")["config"]["providers"]["aisdk"]
    assert (route["baseURL"], route["api"], route["apiKeyEnv"]) == (BASE + "/v1", "openai-completions", hs.KEY_ENV)
    assert route["models"] == [{"id": "deepseek/deepseek-v4.1-flash-1017"}]
    assert next(p for p in patch if p["id"] == "agent-default-model")["config"] == {
        "provider": "aisdk", "model": "deepseek/deepseek-v4.1-flash-1017"}
    assert json.loads((profile / "package.json").read_text())["dsh"]["profile"]["bundles"] == hs.DSH_BUNDLES
    assert env == {"DSH_HOME": str(tmp_path), hs.KEY_ENV: cr.PLACEHOLDER}


def test_claude_code_is_pointed_at_the_gateway_and_every_call_stays_on_the_model(tmp_path):
    env = hs.HARNESSES["claude-code"].prepare(tmp_path, BASE, "openai/gpt-6-luna", "low")
    assert env["ANTHROPIC_BASE_URL"] == BASE and env["ANTHROPIC_AUTH_TOKEN"] == cr.PLACEHOLDER and env["CLAUDE_CONFIG_DIR"] == str(tmp_path)
    assert env["ANTHROPIC_SMALL_FAST_MODEL"] == env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "openai/gpt-6-luna"


def test_no_harness_runs_with_a_permission_bypass_and_each_gets_the_task(tmp_path):
    for harness in hs.HARNESSES.values():
        command = harness.command("make the tests pass", "m/x", tmp_path)
        assert command[0] == harness.program and "make the tests pass" in command
        assert not any(flag in part for part in command for flag in BYPASS), (harness.name, command)


def test_the_environment_of_a_run_holds_no_secret_and_reaches_the_gateway_directly(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "not-a-real-one")
    monkeypatch.setenv("SOME_TOKEN", "also-not")
    env = hr.harness_env(hs.HARNESSES["codex"], tmp_path / "ws", tmp_path / "home", BASE, "m/x", None)
    assert "OPENROUTER_API_KEY" not in env and "SOME_TOKEN" not in env and env[hs.KEY_ENV] == cr.PLACEHOLDER
    assert "127.0.0.1" in env["NO_PROXY"] and env["PYTHONPATH"] == str(tmp_path / "ws" / "src")


def call(**kw):
    return GatewayCall(**{"ts": 1, "wire": "responses", "path": "/v1/responses", "status": 200, "model": "m/x", **kw})


def test_a_run_s_numbers_come_from_the_ledger():
    calls = [call(host="OpenAI", input_tokens=10000, cache_read_tokens=8000, output_tokens=100, cost_usd=0.001, system_hash="a"),
             call(host="OpenAI", input_tokens=12000, cache_read_tokens=10000, cache_write_tokens=500, output_tokens=50,
                  cost_usd=0.002, system_hash="a"),
             call(host="Other", previous_host="OpenAI", input_tokens=3000, output_tokens=10, system_hash="b"),
             call(status=400, error="Unsupported parameter: store"), call(status=402, refused="budget")]
    numbers = hr.ledger_numbers(calls)
    assert {k: numbers[k] for k in ("calls", "prefill_tokens", "cache_read_tokens", "cache_write_tokens", "fresh_tokens",
                                    "output_tokens", "cost_usd", "unpriced", "hit_rate", "hosts", "host_changes", "agents")} == {
        "calls": 3, "prefill_tokens": 25000, "cache_read_tokens": 18000, "cache_write_tokens": 500, "fresh_tokens": 6500,
        "output_tokens": 160, "cost_usd": 0.003, "unpriced": 1, "hit_rate": 0.72, "hosts": {"OpenAI": 2, "Other": 1},
        "host_changes": 1, "agents": 2}
    assert numbers["failed_calls"] == ["400: Unsupported parameter: store", "402: ?"]


def test_the_numbers_count_the_empty_answers_among_the_unpriced():
    calls = [call(host="OpenAI", input_tokens=100, output_tokens=5, cost_usd=0.001, stream=True, stream_end="complete"),
             call(host="tier:auto", stream=True, stream_end="complete"),
             call(host="tier:flex", stream=True, stream_end="harness_closed")]
    numbers = hr.ledger_numbers(calls)
    assert (numbers["unpriced"], numbers["empty"], numbers["unfinished"]) == (2, 1, 1), "a cut stream is not an empty answer"


def test_each_harness_sends_the_headers_it_is_given_to_the_gateway_and_none_otherwise(tmp_path):
    named = {"X-AISDLC-SID": "child-1", "X-AISDLC-Plan": "7"}
    hs.HARNESSES["codex"].prepare(tmp_path / "c", BASE, "m", None, headers=named)
    provider = tomllib.loads((tmp_path / "c" / "config.toml").read_text())["model_providers"]["aisdk"]
    assert provider["http_headers"] == named
    hs.HARNESSES["dsh"].prepare(tmp_path / "d", BASE, "m", None, headers=named)
    patch = json.loads((tmp_path / "d" / "profiles" / "headless" / "cordis.patch.yml").read_text())
    assert patch[0]["config"]["providers"]["aisdk"]["headers"] == named
    env = hs.HARNESSES["claude-code"].prepare(tmp_path / "a", BASE, "m", None, headers=named)
    assert env["ANTHROPIC_CUSTOM_HEADERS"].splitlines() == ["X-AISDLC-SID: child-1", "X-AISDLC-Plan: 7"]
    hs.HARNESSES["codex"].prepare(tmp_path / "c2", BASE, "m", None)
    hs.HARNESSES["dsh"].prepare(tmp_path / "d2", BASE, "m", None)
    assert "http_headers" not in tomllib.loads((tmp_path / "c2" / "config.toml").read_text())["model_providers"]["aisdk"]
    assert "headers" not in json.loads((tmp_path / "d2" / "profiles" / "headless" / "cordis.patch.yml").read_text())[0]["config"][
        "providers"]["aisdk"]
    assert "ANTHROPIC_CUSTOM_HEADERS" not in hs.HARNESSES["claude-code"].prepare(tmp_path / "a2", BASE, "m", None)
