"""The MCP client, against a real server process (tests/fake_mcp_server.py) over stdio. No network."""
import asyncio
import sys
import time
from pathlib import Path

import pytest

from aisdk.adapters.mcp import McpServer
from aisdk.contract import McpServerConfig
from aisdk.contract.errors import ConfigError, ToolError
from aisdk.core import Agent
from aisdk.ports.tools import Tool
from aisdk.testkit import FakeModel, text_response, tool_call_response

FAKE = str(Path(__file__).with_name("fake_mcp_server.py"))


def config(*flags, name="fake", timeout_s=5.0, **extra):
    return McpServerConfig(name=name, command=(sys.executable, "-I", FAKE, *flags), timeout_s=timeout_s, **extra)


def run(coro):
    return asyncio.run(coro)


def tool(server, remote):
    return next(t for t in server.tools() if t.spec.name == f"{server.name}__{remote}")


# --- discover and call --------------------------------------------------------------------------------------------------
def test_the_client_lists_the_tools_with_their_schemas_and_calls_them():
    async def main():
        async with McpServer(config()) as server:
            names = [t.spec.name for t in server.tools()]
            add = tool(server, "add")
            assert isinstance(add, Tool)
            return (names, add.spec, server.protocol_version, await add.call({"a": 2, "b": 3}),
                    await tool(server, "echo").call({"text": "héllo"}))

    names, spec, version, total, echoed = run(main())
    assert names[:2] == ["fake__echo", "fake__add"] and "fake__dotted_name" in names, "odd characters become _"
    assert spec.description == "Add two numbers."
    assert spec.input_schema["required"] == ["a", "b"]
    assert version == "2025-06-18"
    assert (total, echoed) == ("5", "héllo")


def test_a_list_in_several_pages_is_read_to_the_end():
    async def main():
        async with McpServer(config("--paginate")) as server:
            return [t.spec.name for t in server.tools()]

    names = run(main())
    assert len(names) == 10 and names[0] == "fake__echo" and names[-1] == "fake__dotted_name"


def test_an_older_protocol_version_the_client_knows_is_accepted_and_an_unknown_one_is_refused():
    async def old():
        async with McpServer(config("--old-version")) as server:
            return server.protocol_version

    assert run(old()) == "2024-11-05"

    async def bad():
        await McpServer(config("--bad-version")).start()

    with pytest.raises(ConfigError, match="protocol version '1999-01-01'"):
        run(bad())


def test_text_is_returned_and_other_content_becomes_a_one_line_placeholder():
    async def main():
        async with McpServer(config()) as server:
            return await tool(server, "media").call({})

    assert run(main()) == "[image content: image/png]\ncaption"


def test_the_tools_work_in_an_agent_like_any_other_tool():
    async def main():
        async with McpServer(config()) as server:
            model = FakeModel([tool_call_response(("fake__add", {"a": 20, "b": 22})), text_response("it is 42")])
            agent = Agent(model="fake/x", providers=[model], tools=server.tools())
            return await agent.run("add"), model

    result, model = run(main())
    assert result.text == "it is 42"
    part = model.requests[1].messages[2].content[0]
    assert (part.content, part.is_error) == ("42", False)
    assert [t.name for t in model.requests[0].tools][:2] == ["fake__echo", "fake__add"]


def test_a_server_that_prints_noise_and_asks_things_does_not_confuse_the_client():
    async def main():
        async with McpServer(config("--noise")) as server:
            return [await tool(server, "echo").call({"text": str(i)}) for i in range(3)]

    assert run(main()) == ["0", "1", "2"]


# --- errors -----------------------------------------------------------------------------------------------------------------
def test_an_error_reported_by_the_tool_and_a_protocol_error_are_errors_the_model_can_read():
    async def main():
        async with McpServer(config()) as server:
            outcomes = []
            for name in ["fail", "boom"]:
                try:
                    await tool(server, name).call({})
                except ToolError as e:
                    outcomes.append(str(e))
            outcomes.append(await tool(server, "echo").call({"text": "still works"}))
            return outcomes

    assert run(main()) == ["the thing went wrong", "MCP error -32000 in tool boom: kaboom", "still works"]


def test_a_tool_error_becomes_an_error_result_in_the_agent_and_the_run_goes_on():
    async def main():
        async with McpServer(config()) as server:
            model = FakeModel([tool_call_response(("fake__fail", {})), text_response("sorry")])
            return await Agent(model="fake/x", providers=[model], tools=server.tools()).run("go"), model

    result, model = run(main())
    part = model.requests[1].messages[2].content[0]
    assert part.is_error and part.content == "the thing went wrong" and result.stop == "completed"


def test_a_server_that_does_not_answer_in_time_is_an_error_not_a_hang():
    async def main():
        async with McpServer(config(timeout_s=0.3)) as server:
            with pytest.raises(ToolError, match="did not answer tools/call within 0.3 seconds"):
                await tool(server, "silent").call({})
            return await tool(server, "echo").call({"text": "alive"})

    assert run(main()) == "alive"


def test_a_server_that_dies_in_the_middle_of_a_call_turns_the_call_into_an_error():
    async def main():
        async with McpServer(config(timeout_s=30.0)) as server:
            with pytest.raises(ToolError, match="exited"):
                await tool(server, "crash").call({})
            started = time.monotonic()
            for _ in range(3):  # each later call fails at once, however busy the machine: it is never sent to a dead process
                with pytest.raises(ToolError, match="exited"):
                    await tool(server, "echo").call({"text": "x"})
            return time.monotonic() - started

    assert run(main()) < 1.0, "a call after the server died does not wait for its timeout"


def test_start_failures_are_config_errors_that_say_why():
    async def start(server):
        await server.start()

    with pytest.raises(ConfigError, match="could not start"):
        run(start(McpServer(McpServerConfig(name="x", command=("/no/such/program",)))))
    with pytest.raises(ConfigError, match="did not answer initialize within 0.3 seconds"):
        run(start(McpServer(config("--no-init-reply", timeout_s=0.3))))
    with pytest.raises(ConfigError, match=r"exited \(its stderr: fake server starting\)"):
        run(start(McpServer(config("--die-on-list", "--stderr-hello"))))


def test_two_tools_with_the_same_name_here_are_refused():
    class Twice(McpServer):
        async def _request(self, method, params):
            if method == "tools/list":
                tools = [{"name": "a.b"}, {"name": "a_b"}]
                return {"result": {"tools": tools}}
            return await super()._request(method, params)

    with pytest.raises(ConfigError, match="two tools that are named 'fake__a_b'"):
        run(Twice(config()).start())


def test_environment_variables_of_the_config_reach_the_server_process():
    async def main():
        async with McpServer(McpServerConfig(
                name="env", command=(sys.executable, "-I", "-c",
                                     "import os,sys\nfor l in sys.stdin:\n import json;m=json.loads(l)\n"
                                     " if m.get('method')=='initialize':print(json.dumps({'jsonrpc':'2.0','id':m['id'],"
                                     "'result':{'protocolVersion':'2025-06-18'}}),flush=True)\n"
                                     " elif m.get('method')=='tools/list':print(json.dumps({'jsonrpc':'2.0','id':m['id'],"
                                     "'result':{'tools':[{'name':os.environ['MCP_TEST_TOOL']}]}}),flush=True)"),
                env={"MCP_TEST_TOOL": "from_env"})) as server:
            return [t.spec.name for t in server.tools()]

    assert run(main()) == ["env__from_env"]


# --- cancel and clean up ----------------------------------------------------------------------------------------------
def test_closing_ends_the_process_and_closing_twice_is_fine():
    async def main():
        server = McpServer(config())
        await server.start()
        proc = server._proc
        assert proc.returncode is None
        await server.close()
        await server.close()
        return proc.returncode

    assert run(main()) is not None


def test_leaving_the_with_block_after_an_error_still_ends_the_process():
    async def main():
        holder = []
        try:
            async with McpServer(config()) as server:
                holder.append(server._proc)
                raise RuntimeError("the agent failed")
        except RuntimeError:
            pass
        return holder[0].returncode

    assert run(main()) is not None


def test_cancelling_a_call_leaves_nothing_waiting_and_the_server_usable():
    async def main():
        async with McpServer(config()) as server:
            task = asyncio.ensure_future(tool(server, "slow").call({"seconds": 0.4}))
            await asyncio.sleep(0.1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert server._pending == {}
            await asyncio.sleep(0.6)  # the late answer arrives and is ignored
            return await tool(server, "echo").call({"text": "after cancel"})

    assert run(main()) == "after cancel"


def test_cancelling_a_run_while_an_mcp_tool_runs_stops_the_run_and_closing_cleans_up():
    from aisdk.core import CancelToken

    async def main():
        procs = []
        async with McpServer(config()) as server:
            procs.append(server._proc)
            model = FakeModel([tool_call_response(("fake__slow", {"seconds": 5})), text_response("never")])
            agent = Agent(model="fake/x", providers=[model], tools=server.tools())
            token = CancelToken()
            task = asyncio.ensure_future(agent.run("go", cancel=token))
            await asyncio.sleep(0.2)
            token.cancel()
            result = await asyncio.wait_for(task, 3)
        return result, procs[0].returncode

    result, code = run(main())
    assert result.stop == "cancelled" and code is not None
