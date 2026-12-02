"""The mock tools are deterministic and harmless: nothing leaves the workspace and the shell knows only a few commands."""
import asyncio
import os

import pytest

from aisdk.contract import ToolCallPart
from aisdk.contract.errors import ToolError
from aisdk.core.agent import Agent
from aisdk.ports.tools import Tool
from aisdk.testkit import FakeModel, text_response, tool_call_response
from aisdk.testkit.mock_tools import MockWorkspace, calculator, claude_like_tools, get_weather


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def tools():
    workspace = MockWorkspace({"notes/todo.txt": "buy milk\ncall Ana\nbuy bread\n", "README.md": "# Demo\nhello\n"})
    return workspace, {t.spec.name: t for t in claude_like_tools(workspace)}


def call(tools, name, **arguments):
    return run(tools[1][name].call(arguments))


def test_every_mock_tool_is_a_tool_with_a_schema_the_model_can_read(tools):
    assert sorted(tools[1]) == ["bash", "calculator", "edit_file", "get_weather", "grep", "list_dir", "read_file", "write_file"]
    for tool in tools[1].values():
        assert isinstance(tool, Tool) and tool.spec.description and tool.spec.input_schema["type"] == "object"
    assert tools[1]["edit_file"].spec.input_schema["required"] == ["path", "old_string", "new_string"]


def test_read_write_edit_and_list_work_on_the_in_memory_files(tools):
    assert call(tools, "read_file", path="notes/todo.txt") == "1\tbuy milk\n2\tcall Ana\n3\tbuy bread"
    assert call(tools, "read_file", path="notes/todo.txt", offset=2, limit=1) == "2\tcall Ana"
    assert call(tools, "write_file", path="out/new.txt", content="héllo ✓") == "wrote 7 characters to out/new.txt"
    assert tools[0].files["out/new.txt"] == "héllo ✓"
    assert call(tools, "edit_file", path="README.md", old_string="hello", new_string="goodbye") == "edited README.md"
    assert tools[0].files["README.md"] == "# Demo\ngoodbye\n"
    assert call(tools, "list_dir").splitlines() == ["README.md", "notes/", "out/"]
    assert call(tools, "list_dir", path="notes") == "todo.txt"
    assert [name for name, _ in tools[0].calls][:3] == ["read_file", "read_file", "write_file"]


def test_edit_needs_exactly_one_match_and_reports_missing_files_and_directories(tools):
    with pytest.raises(ToolError, match="matches 2 times"):
        call(tools, "edit_file", path="notes/todo.txt", old_string="buy", new_string="get")
    with pytest.raises(ToolError, match="matches 0 times"):
        call(tools, "edit_file", path="notes/todo.txt", old_string="zebra", new_string="x")
    with pytest.raises(ToolError, match="old_string is empty"):
        call(tools, "edit_file", path="README.md", old_string="", new_string="x")
    with pytest.raises(ToolError, match="no such file"):
        call(tools, "read_file", path="nope.txt")
    with pytest.raises(ToolError, match="no such directory"):
        call(tools, "list_dir", path="nowhere")
    with pytest.raises(ToolError, match="is a directory"):
        call(tools, "write_file", path="notes", content="x")
    assert tools[0].files["notes/todo.txt"].count("buy") == 2, "a refused edit changed nothing"


@pytest.mark.parametrize("path", ["../secret", "notes/../../etc/passwd", "/etc/passwd", "~/x", "C:\\Windows", "a\\b", "", "  ", "a\x00b"])
def test_a_path_that_leaves_the_workspace_is_refused_by_every_tool(tools, path):
    for name, extra in (("read_file", {}), ("write_file", {"content": "x"}), ("list_dir", {}), ("grep", {"pattern": "x"})):
        with pytest.raises(ToolError, match="outside the workspace|empty"):
            call(tools, name, path=path, **extra)
    assert set(tools[0].files) == {"notes/todo.txt", "README.md"}


def test_the_workspace_root_may_be_written_out_in_full_and_dots_are_ignored(tools):
    assert call(tools, "read_file", path="/workspace/README.md").startswith("1\t# Demo")
    assert call(tools, "read_file", path="./notes//todo.txt").startswith("1\tbuy milk")


def test_grep_finds_lines_with_file_and_number_in_sorted_order_and_can_be_limited_to_a_path(tools):
    assert call(tools, "grep", pattern="buy") == "notes/todo.txt:1:buy milk\nnotes/todo.txt:3:buy bread"
    assert call(tools, "grep", pattern="hello", path="README.md") == "README.md:2:hello"
    assert call(tools, "grep", pattern="zebra") == "no matches"
    assert call(tools, "grep", pattern="demo", path="notes") == "no matches"
    with pytest.raises(ToolError, match="not valid"):
        call(tools, "grep", pattern="(")


def test_the_mock_shell_runs_only_the_few_commands_it_knows(tools):
    assert call(tools, "bash", command="echo hello   world") == "hello world"
    assert call(tools, "bash", command="pwd") == "/workspace"
    assert call(tools, "bash", command="ls notes") == "todo.txt"
    assert call(tools, "bash", command="cat README.md") == "# Demo\nhello\n"
    assert call(tools, "bash", command="wc -l notes/todo.txt") == "3 notes/todo.txt"
    for bad in ("rm -rf /", "curl http://x", "python -c 1", "sudo ls"):
        with pytest.raises(ToolError, match="command not allowed"):
            call(tools, "bash", command=bad)


@pytest.mark.parametrize("command", ["echo a; rm x", "echo a | cat", "echo a && ls", "cat x > y", "echo $HOME", "echo `id`", "echo a\nrm x",
                                     "cat ../x", "ls /etc", "cat /etc/passwd"])
def test_shell_tricks_and_paths_outside_the_workspace_are_refused(tools, command):
    with pytest.raises(ToolError):
        call(tools, "bash", command=command)
    assert set(tools[0].files) == {"notes/todo.txt", "README.md"}


def test_bash_reports_missing_files_and_empty_commands(tools):
    with pytest.raises(ToolError, match="No such file"):
        call(tools, "bash", command="cat nope.txt")
    with pytest.raises(ToolError, match="No such file"):
        call(tools, "bash", command="wc -l nope.txt")
    with pytest.raises(ToolError, match="empty"):
        call(tools, "bash", command="   ")
    with pytest.raises(ToolError):
        call(tools, "bash", command="echo 'unclosed")


@pytest.mark.parametrize("expression, expected", [("2 + 3", "5"), ("(1 + 2) * 4", "12"), ("10 / 4", "2.5"), ("7 // 2", "3"),
                                                  ("2 ** 10", "1024"), ("-5 + 2", "-3"), ("1 / 3", "0.3333333333")])
def test_the_calculator_does_arithmetic(expression, expected):
    assert run(calculator().call({"expression": expression})) == expected


@pytest.mark.parametrize("expression", ["__import__('os').system('id')", "open('x')", "1 +", "2 ** 1000", "9999999 ** 9", "a + 1", "True + 1", "[1]"])
def test_the_calculator_refuses_everything_but_arithmetic(expression):
    with pytest.raises(ToolError):
        run(calculator().call({"expression": expression}))
    with pytest.raises(ToolError, match="division by zero"):
        run(calculator().call({"expression": "1 / 0"}))


def test_the_weather_is_the_same_every_time_for_a_city_and_differs_between_cities():
    tool = get_weather()
    first = run(tool.call({"city": "Hanoi"}))
    assert first == run(tool.call({"city": "Hanoi"})) and first.startswith("Hanoi: ")
    assert run(tool.call({"city": " hanoi "})).split(": ", 1)[1] == first.split(": ", 1)[1], "case and spaces do not change it"
    assert len({run(tool.call({"city": c})) for c in ["Hanoi", "Paris", "Oslo", "Lima", "Cairo"]}) > 1
    with pytest.raises(ToolError, match="city is empty"):
        run(tool.call({"city": "  "}))


def test_arguments_are_checked_before_the_tool_runs(tools):
    with pytest.raises(ToolError, match="path is required"):
        call(tools, "read_file")
    with pytest.raises(ToolError, match="unexpected argument color"):
        call(tools, "read_file", path="README.md", color="red")
    with pytest.raises(ToolError, match="offset must be a integer"):
        call(tools, "read_file", path="README.md", offset="2")
    with pytest.raises(ToolError, match="must be a string"):
        call(tools, "write_file", path="x", content=5)
    assert tools[0].calls == [], "a refused call is not recorded as work done"


def test_nothing_touches_the_real_disk(tools, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    call(tools, "write_file", path="real.txt", content="x")
    call(tools, "bash", command="echo hi")
    assert os.listdir(tmp_path) == []


def test_an_agent_can_use_the_tools_end_to_end_and_the_model_reads_their_errors(tools):
    model = FakeModel([tool_call_response(("read_file", {"path": "missing.txt"}), ("calculator", {"expression": "6*7"})),
                       text_response("done")])
    result = run(Agent(model="fake/x", providers=[model], tools=list(tools[1].values())).run("go"))
    contents = {p.call_id: (p.content, p.is_error) for p in result.messages[2].content}
    assert contents["call_1"] == ("read_file: no such file: missing.txt", True) and contents["call_2"] == ("42", False)
    assert [t.name for t in model.requests[0].tools][:2] == ["read_file", "write_file"]
