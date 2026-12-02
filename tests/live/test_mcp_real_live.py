"""The MCP client against a real server written by someone else: the filesystem server of the Model Context Protocol project,
started with ``npx``, next to our own code tools server. No model and no key: a scripted model makes the calls.

It needs Node with ``npx`` and a network that reaches the npm registry, so like the other live tests it runs only with
``AISDK_LIVE=1``.
"""
import asyncio
import json
import shutil
from pathlib import Path

import pytest

from aisdk.adapters.mcp import McpServer
from aisdk.config_loader import config_from_dict, open_agent
from aisdk.contract import ToolCallPart
from aisdk.contract.config import McpServerConfig, PolicyConfig, PolicyRule
from aisdk.contract.errors import ToolError
from aisdk.core.pipeline import compose
from aisdk.core.policy import policy_middleware
from aisdk.testkit import FakeModel, text_response, tool_call_response

pytestmark = [pytest.mark.live, pytest.mark.skipif(shutil.which("npx") is None, reason="needs Node with npx")]

REPO = Path(__file__).resolve().parents[2]
CODETOOLS = REPO / "tests" / "servers" / "codetools_server.py"
FS_COMMAND = ("npx", "-y", "@modelcontextprotocol/server-filesystem", str(REPO))
CODE_COMMAND = ("python3", "-I", str(CODETOOLS), str(REPO))
WRITE_TOOLS = ("write_file", "edit_file", "move_file", "create_directory")
KNOWN_PROTOCOLS = {"2025-06-18", "2025-03-26", "2024-11-05"}


class Remote:
    """A started server and a way to call it, on one event loop kept open for the whole module."""

    def __init__(self, name, command):
        self.loop = asyncio.new_event_loop()
        self.server = McpServer(McpServerConfig(name=name, command=command, timeout_s=180))
        self.loop.run_until_complete(self.server.start())

    def call(self, tool, **arguments):
        return self.loop.run_until_complete(self.server.call_tool(tool, arguments))

    def close(self):
        self.loop.run_until_complete(self.server.close())
        self.loop.close()


@pytest.fixture(scope="module")
def fs():
    remote = Remote("fs", FS_COMMAND)
    yield remote
    remote.close()


def run(coro):
    return asyncio.run(coro)


def names(server):
    return {t.spec.name for t in server.server.tools()}


# --- the real server, on its own --------------------------------------------------------------------------------------
def test_the_client_connects_to_the_real_filesystem_server_and_lists_its_tools(fs, report):
    tools = names(fs)
    expected = {f"fs__{n}" for n in ("read_text_file", "list_directory", "search_files", "directory_tree", "get_file_info",
                                     "list_allowed_directories", *WRITE_TOOLS)}
    assert expected <= tools and fs.server.protocol_version in KNOWN_PROTOCOLS
    for tool in fs.server.tools():
        assert tool.spec.description and tool.spec.input_schema["type"] == "object"
    report(protocol=fs.server.protocol_version, tools=len(tools), writers=sorted(t for t in tools if t.split("__")[1] in WRITE_TOOLS))


def test_it_reads_a_real_file_of_this_repository_and_pages_with_head_and_tail(fs):
    head = fs.call("read_text_file", path=str(REPO / "src/aisdk/core/loop.py"), head=3)
    assert head.splitlines()[0] == '"""The loop of an agent, as a pure function.' and len(head.splitlines()) == 3
    tail = fs.call("read_text_file", path=str(REPO / "src/aisdk/core/loop.py"), tail=2)
    assert "raise TypeError" in tail, "tail counts the empty piece after the final newline, so tail=2 is the last line (a quirk of that server)"
    assert fs.call("read_text_file", path=str(REPO / "src/aisdk/core/loop.py"), tail=1) == ""


def test_the_server_keeps_its_own_jail_and_its_errors_reach_us_as_tool_errors(fs):
    with pytest.raises(ToolError, match="Access denied - path outside allowed directories"):
        fs.call("read_text_file", path="/etc/passwd")
    with pytest.raises(ToolError, match="ENOENT|no such file"):
        fs.call("read_text_file", path=str(REPO / "no/such/file.py"))
    assert str(REPO) in fs.call("list_allowed_directories")


def test_search_files_matches_paths_by_glob_not_content_which_is_why_a_content_search_tool_is_needed(fs, report):
    found = fs.call("search_files", path=str(REPO / "src"), pattern="**/*loop*")
    assert str(REPO / "src/aisdk/core/loop.py") in found
    assert fs.call("search_files", path=str(REPO / "src"), pattern="def step") == "No matches found", "it never looks inside files"
    report(plain_word_finds=fs.call("search_files", path=str(REPO / "src"), pattern="loop")[:40])


def test_the_directory_tree_is_json_and_lists_the_real_layers(fs):
    tree = json.loads(fs.call("directory_tree", path=str(REPO / "src/aisdk"), excludePatterns=["__pycache__"]))
    top = {entry["name"] for entry in tree}
    assert {"core", "ports", "adapters", "contract", "testkit"} <= top


def test_file_info_and_directory_listing_work(fs):
    info = fs.call("get_file_info", path=str(REPO / "README.md"))
    assert "size" in info.lower() and "isFile: true" in info
    listing = fs.call("list_directory", path=str(REPO / "src/aisdk"))
    assert "[DIR] core" in listing and "[FILE] registry.py" in listing


# --- the policy keeps a model from changing the repository ------------------------------------------------------------
def test_a_policy_that_denies_the_four_writing_tools_stops_them_before_they_reach_the_server(fs):
    victim = REPO / ".live-test-must-not-exist.txt"
    rules = tuple(PolicyRule(tool=f"fs__{name}", action="deny", reason="this agent only reads") for name in WRITE_TOOLS)
    tools = {t.spec.name: t for t in fs.server.tools()}

    async def terminal(call):
        from aisdk.contract import ToolResultPart
        return ToolResultPart(call_id=call.id, content=await tools[call.name].call(call.arguments))

    handler = compose([policy_middleware(PolicyConfig(rules=rules))], terminal)
    attempts = [("fs__write_file", {"path": str(victim), "content": "x"}),
                ("fs__edit_file", {"path": str(REPO / "README.md"), "edits": [{"oldText": "AIsdk", "newText": "X"}]}),
                ("fs__move_file", {"source": str(REPO / "README.md"), "destination": str(victim)}),
                ("fs__create_directory", {"path": str(victim) + ".d"})]
    for index, (name, arguments) in enumerate(attempts):
        result = fs.loop.run_until_complete(handler(ToolCallPart(id=f"w{index}", name=name, arguments=arguments)))
        assert result.is_error and "this agent only reads" in result.content
    assert not victim.exists() and not Path(str(victim) + ".d").exists() and (REPO / "README.md").exists()
    allowed = fs.loop.run_until_complete(handler(ToolCallPart(id="r", name="fs__list_allowed_directories", arguments={})))
    assert not allowed.is_error and str(REPO) in allowed.content


# --- both servers in one agent ----------------------------------------------------------------------------------------
def two_servers_config(**extra):
    rules = [{"tool": f"fs__{name}", "action": "deny", "reason": "read only"} for name in WRITE_TOOLS]
    return config_from_dict({
        "model": "fake/x", "policy": {"rules": rules},
        "mcp": [{"name": "fs", "command": list(FS_COMMAND), "timeout_s": 180}, {"name": "code", "command": list(CODE_COMMAND), "timeout_s": 60}],
        **extra})


def test_one_agent_uses_the_real_filesystem_server_and_our_code_tools_together(report):
    loop_py = str(REPO / "src/aisdk/core/loop.py")
    model = FakeModel([
        tool_call_response(("fs__read_text_file", {"path": loop_py, "head": 1}),
                           ("code__grep", {"pattern": "^def step", "path": "src/aisdk/core", "output_mode": "content"}),
                           ("code__outline", {"path": "src/aisdk/core/loop.py"}),
                           ("fs__write_file", {"path": str(REPO / ".live-test-must-not-exist.txt"), "content": "x"})),
        text_response("done")])

    async def go():
        async with open_agent(two_servers_config(), providers=[model]) as agent:
            return await agent.run("look at the loop")

    result = run(go())
    results = {p.call_id: p for p in result.messages[2].content}
    assert result.stop == "completed"
    assert "The loop of an agent" in results["call_1"].content and not results["call_1"].is_error
    assert results["call_2"].content.startswith("src/aisdk/core/loop.py:") and "def step(" in results["call_2"].content
    assert "class RunState" in results["call_3"].content and "def step" in results["call_3"].content
    assert results["call_4"].is_error and "read only" in results["call_4"].content
    assert not (REPO / ".live-test-must-not-exist.txt").exists()
    offered = {t.name for t in model.requests[0].tools}
    assert {"fs__read_text_file", "fs__search_files", "code__grep", "code__glob", "code__read", "code__ls", "code__outline",
            "code__bash"} <= offered
    report(tools_offered=len(offered), servers=["fs (npx, third party)", "code (ours)"])


def test_tool_search_finds_the_content_search_tool_among_the_twenty_tools_of_both_servers(report):
    model = FakeModel([
        tool_call_response(("tool_search", {"query": "search inside files for a regular expression"})),
        tool_call_response(("code__grep", {"pattern": "class RunState", "path": "src"})), text_response("found")])

    async def go():
        config = two_servers_config(tool_search={"enabled": True, "pinned": [], "max_results": 5})
        async with open_agent(config, providers=[model]) as agent:
            return await agent.run("where is RunState defined")

    result = run(go())
    first_tools = {t.name for t in model.requests[0].tools}
    assert first_tools == {"tool_search"}, "only the search tool is shown at first"
    found = result.messages[2].content[0].content
    assert "code__grep" in found
    grep_result = result.messages[4].content[0].content
    assert grep_result.strip() == "src/aisdk/core/loop.py"
    report(shown_at_first=sorted(first_tools), search_hit="code__grep" in found)
