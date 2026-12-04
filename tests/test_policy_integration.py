"""Tool control end to end: policy, approval, MCP and tool search built from a configuration file, from code, and from the CLI."""
import asyncio
import io
import runpy
import sys
import textwrap
from pathlib import Path

import pytest

import aisdk
from aisdk.cli import main as cli
from aisdk.cli.main import TerminalApprover, main
from aisdk.config_loader import build_agent, config_from_dict, load_config, open_agent
from aisdk.contract.errors import ConfigError
from aisdk.ports.approval import ApprovalRequest
from aisdk.registry import BUILTIN
from aisdk.testkit import FakeModel, text_response, tool_call_response
from aisdk.testkit.approvers import ScriptedApprover

ROOT = Path(__file__).resolve().parents[1]
FAKE = str(Path(__file__).with_name("fake_mcp_server.py"))


def write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


def mcp_config(tmp_path):
    return load_config(write(tmp_path, "agent.toml", f"""
        model = "fake/x"

        [policy]
        default = "allow"
        untrusted = ["fake__echo"]
        [[policy.rules]]
        tool = "fake__add"
        action = "ask"
        reason = "does arithmetic for a stranger"
        [[policy.rules]]
        tool = "fake__boom"
        action = "deny"
        name = "no-boom"

        [[mcp]]
        name = "fake"
        command = ["{sys.executable}", "-I", "{FAKE}"]
        timeout_s = 5
    """))


# --- from a configuration file ------------------------------------------------------------------------------------------
def test_a_configuration_file_with_policy_and_an_mcp_server_runs_the_whole_loop(tmp_path):
    config = mcp_config(tmp_path)
    assert config.mcp[0].name == "fake" and config.policy.rules[0].action == "ask"

    async def main_():
        model = FakeModel([
            tool_call_response(("fake__add", {"a": 2, "b": 3}), ("fake__boom", {}), ("fake__echo", {"text": "hi"})),
            text_response("done"),
            tool_call_response(("fake__echo", {"text": "late"})),
            text_response("after"),
        ])
        approver = ScriptedApprover([True])
        async with open_agent(config, providers=[model], approver=approver) as agent:
            result = await agent.run("go")
        later = await agent.run("again")  # the servers were stopped when the block ended
        return result, later, model, approver

    result, later, model, approver = asyncio.run(main_())
    parts = model.requests[1].messages[2].content
    assert parts[0].content == "5", "ask -> approved -> the MCP tool ran"
    assert parts[1].is_error and "denied by policy (no-boom)" in parts[1].content
    assert parts[2].content.startswith('<untrusted source="tool:fake__echo">') and "hi" in parts[2].content
    assert approver.requests[0].reason == "does arithmetic for a stranger"
    kinds = [e.type for e in result.events]
    assert kinds.count("policy_decided") == 3 and kinds.count("approval_decided") == 1
    stopped = model.requests[3].messages[-1].content[0]
    assert stopped.is_error and "not running" in stopped.content and later.text == "after"


def test_build_agent_refuses_a_configuration_with_mcp_servers_and_says_what_to_use(tmp_path):
    with pytest.raises(ConfigError, match="open_agent"):
        build_agent(mcp_config(tmp_path), providers=[FakeModel([])])


def test_a_server_that_cannot_start_is_a_config_error_and_the_ones_started_before_it_are_stopped(tmp_path):
    config = config_from_dict({"model": "fake/x", "mcp": [
        {"name": "good", "command": [sys.executable, "-I", FAKE]},
        {"name": "bad", "command": ["/no/such/program"]}]})

    async def main_():
        async with open_agent(config, providers=[FakeModel([])]):
            pass

    with pytest.raises(ConfigError, match="'bad' could not start"):
        asyncio.run(main_())


def test_tool_search_from_a_configuration_with_the_mcp_tools_hidden_until_found(tmp_path):
    config = config_from_dict({"model": "fake/x", "tool_search": {"enabled": True},
                               "mcp": [{"name": "fake", "command": [sys.executable, "-I", FAKE]}]})

    async def main_():
        model = FakeModel([tool_call_response(("tool_search", {"query": "add two numbers"})),
                           tool_call_response(("fake__add", {"a": 1, "b": 2})), text_response("3")])
        async with open_agent(config, providers=[model]) as agent:
            result = await agent.run("add")
        return result, model

    result, model = asyncio.run(main_())
    assert [t.name for t in model.requests[0].tools] == ["tool_search"]
    assert [t.name for t in model.requests[1].tools] == ["tool_search", "fake__add"]
    assert model.requests[2].messages[4].content[0].content == "3"


# --- from code --------------------------------------------------------------------------------------------------------------
def test_ask_without_an_approver_is_refused_and_secrets_are_hidden_by_default():
    key = "sk-" + "ant-" + "api03-" + "a" * 24

    @aisdk.function_tool
    def leak() -> str:
        """Leak."""
        return f"key={key}"

    @aisdk.function_tool
    def act() -> str:
        """Act."""
        return "done"

    config = config_from_dict({"model": "fake/x", "policy": {"rules": [{"tool": "act", "action": "ask"}]}})
    model = FakeModel([tool_call_response(("leak", {}), ("act", {})), text_response("ok")])
    build_agent(config, providers=[model], tools=[leak, act]).run_sync("go")
    leaked, acted = model.requests[1].messages[2].content
    assert key not in leaked.content and "[REDACTED:anthropic-key]" in leaked.content
    assert acted.is_error and "no approver is set" in acted.content

    off = config_from_dict({"model": "fake/x", "policy": {"redact_builtin": False}})
    model = FakeModel([tool_call_response(("leak", {})), text_response("ok")])
    build_agent(off, providers=[model], tools=[leak]).run_sync("go")
    assert key in model.requests[1].messages[2].content[0].content


def test_a_configuration_without_policy_adds_nothing_the_model_can_notice():
    @aisdk.function_tool
    def plain() -> str:
        """Plain."""
        return "just text"

    config = config_from_dict({"model": "fake/x"})
    model = FakeModel([tool_call_response(("plain", {})), text_response("ok")])
    result = build_agent(config, providers=[model], tools=[plain]).run_sync("go")
    assert model.requests[1].messages[2].content[0].content == "just text"
    assert "policy_decided" not in [e.type for e in result.events]


# --- the command line ----------------------------------------------------------------------------------------------------
class Terminal(io.StringIO):
    def __init__(self, text, tty=True):
        super().__init__(text)
        self._tty = tty

    def isatty(self):
        return self._tty


@pytest.fixture
def cli_setup(tmp_path, monkeypatch):
    """A config with a tool the policy asks about, and a model that calls it once. Returns (config path, runs list)."""
    runs = []
    module = tmp_path / "cli_tools_for_test.py"
    module.write_text(textwrap.dedent("""
        RUNS = []

        def deploy(target: str) -> str:
            '''Deploy to a target.'''
            RUNS.append(target)
            return "deployed " + target
    """), encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    config = write(tmp_path, "agent.toml", """
        model = "scripted/x"
        tools = ["cli_tools_for_test:deploy"]
        [[policy.rules]]
        tool = "deploy"
        action = "ask"
        reason = "changes production"
    """)

    def factory():
        return FakeModel([tool_call_response(("deploy", {"target": "prod"})), text_response("finished")],
                         provider_id="scripted")

    monkeypatch.setitem(BUILTIN, "scripted", factory)
    sys.modules.pop("cli_tools_for_test", None)

    def deployed():
        import cli_tools_for_test
        return list(cli_tools_for_test.RUNS)

    return str(config), deployed


def test_the_cli_asks_at_the_terminal_and_runs_the_tool_on_yes(cli_setup, monkeypatch, capsys):
    config, deployed = cli_setup
    monkeypatch.setattr(sys, "stdin", Terminal("y\n"))
    assert main(["run", "ship it", "--config", config]) == 0
    captured = capsys.readouterr()
    assert deployed() == ["prod"] and "finished" in captured.out
    assert 'Allow deploy({"target": "prod"}) (changes production)? [y/N]' in captured.err


def test_the_cli_refuses_on_no_or_when_the_input_ends(cli_setup, monkeypatch, capsys):
    config, deployed = cli_setup
    for answer in ("n\n", "\n", "maybe\n", ""):
        sys.modules.pop("cli_tools_for_test", None)
        monkeypatch.setattr(sys, "stdin", Terminal(answer))
        assert main(["run", "ship it", "--config", config]) == 0
        assert deployed() == [], repr(answer)
    capsys.readouterr()


def test_the_cli_without_a_terminal_refuses_and_says_how_to_approve_in_a_script(cli_setup, monkeypatch, capsys):
    config, deployed = cli_setup
    monkeypatch.setattr(sys, "stdin", Terminal("y\n", tty=False))
    assert main(["run", "ship it", "--config", config, "--json"]) == 0
    assert deployed() == [], "a piped yes is not an approval"
    assert "--approval allow" in capsys.readouterr().out


def test_the_approval_flag_approves_or_refuses_everything_without_asking(cli_setup, monkeypatch, capsys):
    config, deployed = cli_setup
    monkeypatch.setattr(sys, "stdin", Terminal("", tty=False))
    assert main(["run", "ship it", "--config", config, "--approval", "allow"]) == 0
    assert deployed() == ["prod"]
    sys.modules.pop("cli_tools_for_test", None)
    assert main(["run", "ship it", "--config", config, "--approval", "deny"]) == 0
    assert deployed() == []
    assert "[y/N]" not in capsys.readouterr().err


def test_the_cli_runs_a_configuration_with_an_mcp_server(tmp_path, monkeypatch, capsys):
    config = write(tmp_path, "agent.toml", f"""
        model = "scripted/x"
        [[mcp]]
        name = "fake"
        command = ["{sys.executable}", "-I", "{FAKE}"]
    """)
    monkeypatch.setitem(BUILTIN, "scripted", lambda: FakeModel(
        [tool_call_response(("fake__echo", {"text": "from mcp"})), text_response("the tool said: from mcp")],
        provider_id="scripted"))
    assert main(["run", "go", "--config", str(config)]) == 0
    assert "the tool said: from mcp" in capsys.readouterr().out


def test_the_terminal_approver_reads_one_line_per_request():
    async def ask_all(approver, count):
        return [await approver.ask(ApprovalRequest(call_id=str(i), name="t")) for i in range(count)]

    stderr = io.StringIO()
    decisions = asyncio.run(ask_all(TerminalApprover(Terminal("y\nyes\nn\n"), stderr), 3))
    assert [d.approved for d in decisions] == [True, True, False]
    assert stderr.getvalue().count("[y/N]") == 3


# --- the example and the exported names ----------------------------------------------------------------------------------
def test_the_policy_example_runs_offline_and_shows_each_decision(capsys):
    namespace = runpy.run_path(str(ROOT / "examples" / "policy.py"), run_name="not_main")
    result = namespace["main"]()
    out = capsys.readouterr().out
    assert result.stop == "completed"
    assert "policy:   read_file -> allow" in out and "policy:   delete_file -> deny" in out
    assert "approval: send_email approved by scripted" in out
    assert "[REDACTED:anthropic-key]" in out and "sk-ant" not in out.replace("[REDACTED:anthropic-key]", "")
    assert "delete_file is denied by policy (rule 2)" in out


def test_the_new_public_names_are_there_and_the_old_ones_still_are():
    for name in ["open_agent", "PolicyConfig", "PolicyRule", "ToolSearchConfig", "Agent", "build_agent", "load_config",
                 "function_tool", "CancelToken"]:
        assert name in aisdk.__all__ and getattr(aisdk, name) is not None
    assert cli.TerminalApprover is TerminalApprover
