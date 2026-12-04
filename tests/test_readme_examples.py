"""The code in the README works as written: its configuration blocks load and build, and its Python runs, with a scripted model
in place of the network. These tests read the README's code blocks only, never its wording."""
import asyncio
import re
import tomllib

import pytest
from pathlib import Path

from aisdk.adapters.mcp import McpServer
from aisdk.adapters.skills import discover_skills
from aisdk.config_loader import build_agent, config_from_dict, gateway_config_from_dict
from aisdk.contract import ToolCallPart
from aisdk.core import function_tool
from aisdk.core.policy import Policy
from aisdk.testkit import FakeModel, tool_call_response

REPO = Path(__file__).resolve().parents[1]
README = REPO / "README.md"


def block(language: str, holding: str) -> str:
    """The README's code block in this language that holds this text."""
    return next(b for b in re.findall(rf"```{language}\n(.*?)```", README.read_text(encoding="utf-8"), re.S) if holding in b)


# ---------------------------------------------------------------- the read-only code agent (MCP and skills)


def code_agent_config() -> dict:
    return tomllib.loads('model = "echo/demo"\n' + block("toml", 'name = "code"'))


def test_the_code_agent_configuration_parses_and_names_files_that_exist():
    config = config_from_dict(code_agent_config())
    assert [s.name for s in config.mcp] == ["fs", "code"] and config.instructions.skills == ("examples/skills",)
    server_file = config.mcp[1].command[-2]
    assert (REPO / server_file).is_file() and (REPO / config.instructions.skills[0]).is_dir()
    assert "@modelcontextprotocol/server-filesystem" in config.mcp[0].command


def test_the_code_server_starts_from_the_repository_root_and_the_skills_load_from_there(monkeypatch):
    monkeypatch.chdir(REPO)
    config = config_from_dict(code_agent_config())
    server = McpServer(config.mcp[1])

    async def go():
        await server.start()
        try:
            return sorted(t.spec.name for t in server.tools()), await server.call_tool("grep", {"pattern": "^def step", "path": "src/aisdk/core"})
        finally:
            await server.close()

    names, found = asyncio.run(go())
    assert names == ["code__bash", "code__glob", "code__grep", "code__ls", "code__outline", "code__read"]
    assert found == "src/aisdk/core/loop.py"
    assert [s.name for s in discover_skills(config.instructions.skills)] == ["answer-with-citations", "search-codebase"]


def test_the_code_agent_policy_refuses_the_writing_tool_it_names():
    policy = Policy(config_from_dict(code_agent_config()).policy)
    assert policy.decide(ToolCallPart(id="1", name="fs__write_file", arguments={})).action == "deny"
    assert policy.decide(ToolCallPart(id="2", name="fs__read_text_file", arguments={})).action == "allow"


# ---------------------------------------------------------------- structured output


def test_the_structured_output_python_runs_with_a_scripted_model():
    code = block("python", "output=Invoice")
    network = 'build_agent(config_from_dict({"model": "openrouter/deepseek/deepseek-v4.1-flash-1017"}))'
    assert network in code
    model = FakeModel([tool_call_response(("final_result", {"number": "HD-0042", "currency": "VND", "total": 590000}))])
    space = {"FAKE": model}
    exec(code.replace(network, 'build_agent(config_from_dict({"model": "fake/x"}), providers=[FAKE])'), space)
    assert space["invoice"].number == "HD-0042" and space["invoice"].total == 590000 and space["result"].stop == "completed"


def test_the_output_block_loads():
    config = config_from_dict({"model": "echo/demo", **tomllib.loads(block("toml", "[output]"))})
    assert config.output.model == "shop.models:Invoice" and config.output.mode == "tool" and config.output.max_retries == 2


# ---------------------------------------------------------------- subagents


def test_the_subagent_configuration_loads_and_builds_with_the_example_files():
    data = {"model": "echo/demo", **tomllib.loads(block("toml", "[[subagents]]"))}
    data["multiagent"]["agents_dir"] = str(REPO / "examples" / "agents")
    data["multiagent"]["tool_map"] = {"Read": "read", "Grep": "grep", "Glob": "glob"}
    data["multiagent"]["model_map"] = {"haiku": "echo/small"}
    config = config_from_dict(data)
    assert config.subagents[0].name == "pricer" and config.subagents[0].cache == "auto" and config.multiagent.max_parallel == 4

    @function_tool
    def price(item: str) -> str:
        """Price."""
        return "1"

    made = [price]
    for name in ("read", "grep", "glob"):
        def anything(path: str = "") -> str:
            """A stand-in."""
            return ""
        anything.__name__ = name
        made.append(function_tool(anything))
    agent = build_agent(config, tools=made)
    delegate = agent._runner._tools["delegate"]
    assert sorted(delegate.children) == ["pricer", "researcher", "reviewer"]


# ---------------------------------------------------------------- the gateway


def test_the_gateway_block_loads():
    config = gateway_config_from_dict(tomllib.loads(block("toml", "[[routes]]")))
    assert config.routes[0].hosts == ("deepinfra/fp8", "sail-research/fp4/us") and config.max_usd == 5.0


def test_the_codex_block_points_codex_at_the_gateway_s_responses_endpoint():
    codex = tomllib.loads(block("toml", "[model_providers.aisdk]"))
    provider = codex["model_providers"][codex["model_provider"]]
    assert provider["base_url"] == "http://127.0.0.1:8787/v1" and provider["wire_api"] == "responses"
    assert provider["env_key"] == "AISDK_GATEWAY_KEY" and codex["model"] == "openai/gpt-6-luna"
    assert provider["stream_max_retries"] == 20, "flex refuses with empty streams when busy: Codex retries more than its 5"
    gateway = gateway_config_from_dict(tomllib.loads(block("toml", "[[routes]]")))
    assert gateway.listen == "127.0.0.1:8787", "the Codex block points at the gateway the README sets up"


def test_the_deepseek_harness_block_points_its_route_at_the_gateway_s_chat_endpoint():
    yaml = pytest.importorskip("yaml")
    patch = yaml.safe_load(block("yaml", "llm-pi-ai"))
    route = next(p for p in patch if p["id"] == "llm-pi-ai")["config"]["providers"]["aisdk"]
    assert route["baseURL"] == "http://127.0.0.1:8787/v1" and route["api"] == "openai-completions"
    assert route["apiKeyEnv"] == "AISDK_GATEWAY_KEY"
    default = next(p for p in patch if p["id"] == "agent-default-model")["config"]
    assert default == {"provider": "aisdk", "model": route["models"][0]["id"]}
