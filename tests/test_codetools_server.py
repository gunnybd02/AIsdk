"""The code-reading MCP server, spoken to by the real MCP client over a real process: every tool, the ripgrep and Python searches
agreeing, and everything a model might try to get out of the root or into a shell."""
import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aisdk.adapters.mcp import McpServer
from aisdk.contract.config import McpServerConfig
from aisdk.contract.errors import ToolError

SERVER = Path(__file__).with_name("servers") / "codetools_server.py"
REPO = Path(__file__).resolve().parents[1]
HAS_RG = shutil.which("rg") is not None


class Code:
    """One running server and a way to call its tools, on one event loop kept open for the test."""

    def __init__(self, root: Path, *flags: str):
        self.loop = asyncio.new_event_loop()
        config = McpServerConfig(name="code", command=(sys.executable, "-I", str(SERVER), str(root), *flags), timeout_s=30)
        self.server = McpServer(config)
        self.loop.run_until_complete(self.server.start())

    def __call__(self, name: str, **arguments) -> str:
        return self.loop.run_until_complete(self.server.call_tool(name, arguments))

    def raw(self, name: str, **arguments):
        return self.loop.run_until_complete(self.server.call_tool(name, arguments))

    def close(self):
        self.loop.run_until_complete(self.server.close())
        self.loop.close()


def build_tree(base: Path) -> Path:
    root = base / "proj"
    files = {
        "README.md": "# Demo project\nNothing here but a readme.\n",
        "src/app.py": 'class App:\n    """The application."""\n\n    def run(self):\n        """Run it."""\n        return helper()\n\n'
                      'async def serve(port):\n    """Serve on a port."""\n    return port\n\n\ndef helper():\n    return 42\n',
        "src/util.py": "def helper_two():\n    return 'Helper'\n\n# TODO: remove --verbose flag\n",
        "docs/notes.md": "notes about the app\nTODO write more\n",
        "data/blob.bin": None,
        "src/many.txt": "".join(f"match line {i}\n" for i in range(300)),
        "src/long.txt": "x" * 5000 + "\n",
        "src/lines.txt": "".join(f"line {i} " + "y" * 90 + "\n" for i in range(5000)),
        ".hidden/secret.txt": "match hidden secret\n",
        ".git/config": "match in git config\n",
        "node_modules/pkg/index.js": "match in node_modules\n",
        "__pycache__/app.cpython-313.pyc": "match in pyc\n",
    }
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if text is None:
            path.write_bytes(b"\x00\x01\x02 match binary")
        else:
            path.write_text(text, encoding="utf-8")
    (base / "outside.txt").write_text("match outside the root\n", encoding="utf-8")
    (base / "outside_dir").mkdir()
    (base / "outside_dir" / "inner.txt").write_text("match inside outside_dir\n", encoding="utf-8")
    (root / "link_file").symlink_to(base / "outside.txt")
    (root / "link_dir").symlink_to(base / "outside_dir")
    return root


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    return build_tree(tmp_path_factory.mktemp("world"))


@pytest.fixture(scope="module", params=["rg", "python"] if HAS_RG else ["python"])
def code(request, tree):
    server = Code(tree, *(["--no-rg"] if request.param == "python" else []))
    yield server
    server.close()


def lines(text):
    return text.splitlines()


# --- the tools --------------------------------------------------------------------------------------------------------
def test_the_server_lists_six_read_only_tools_with_schemas(tree):
    process = subprocess.run([sys.executable, "-I", str(SERVER), str(tree)],
                             input='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}\n'
                             '{"jsonrpc":"2.0","method":"notifications/initialized"}\n{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
                             'not json at all\n{"jsonrpc":"2.0","id":3,"method":"ping"}\n{"jsonrpc":"2.0","id":4,"method":"nope"}\n',
                             capture_output=True, text=True, timeout=30)
    replies = [json.loads(line) for line in process.stdout.splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3, 4], "a notification and a garbage line get no answer and break nothing"
    assert replies[0]["result"]["protocolVersion"] == "2025-06-18" and replies[3]["error"]["code"] == -32601
    tools = {t["name"]: t for t in replies[1]["result"]["tools"]}
    assert sorted(tools) == ["bash", "glob", "grep", "ls", "outline", "read"]
    assert all(t["annotations"] == {"readOnlyHint": True} and t["description"] and t["inputSchema"]["type"] == "object" for t in tools.values())
    assert tools["grep"]["inputSchema"]["required"] == ["pattern"]


def test_the_client_sees_the_tools_under_the_server_name(tree):
    server = Code(tree)
    try:
        assert sorted(t.spec.name for t in server.server.tools()) == ["code__bash", "code__glob", "code__grep", "code__ls", "code__outline", "code__read"]
    finally:
        server.close()


def test_grep_lists_files_counts_and_shows_lines_and_skips_hidden_vendor_and_binary_files(code):
    assert lines(code("grep", pattern="match")) == ["src/many.txt"], "binary, hidden, vendor and bytecode files are skipped"
    assert code("grep", pattern="helper", output_mode="count") == "src/app.py:2\nsrc/util.py:1"
    assert lines(code("grep", pattern="def helper", output_mode="content")) == ["src/app.py:13:def helper():", "src/util.py:1:def helper_two():"]
    assert lines(code("grep", pattern="def helper", output_mode="content", line_numbers=False))[0] == "src/app.py:def helper():"


def test_grep_case_glob_path_and_context(code):
    assert lines(code("grep", pattern="Helper")) == ["src/util.py"], "case sensitive by default"
    assert lines(code("grep", pattern="HELPER", case_insensitive=True)) == ["src/app.py", "src/util.py"]
    assert lines(code("grep", pattern="TODO", glob="*.md")) == ["docs/notes.md"]
    assert lines(code("grep", pattern="TODO", path="src")) == ["src/util.py"]
    assert lines(code("grep", pattern="TODO", path="docs/notes.md", output_mode="content")) == ["docs/notes.md:2:TODO write more"]
    assert code("grep", pattern="return 42", output_mode="content", context=1) == "src/app.py-13-def helper():\nsrc/app.py:14:    return 42"
    assert code("grep", pattern="zebra") == "no matches"


def test_grep_cuts_long_results_and_says_how_to_get_the_rest(code):
    assert len(lines(code("grep", pattern="match line", output_mode="content", glob="many.txt", head_limit=5))) == 6
    assert "295 more lines" in code("grep", pattern="match line", output_mode="content", glob="many.txt", head_limit=5)
    default = lines(code("grep", pattern="match line", output_mode="content", glob="many.txt"))
    assert len(default) == 101 and "200 more lines" in default[-1]
    assert len(lines(code("grep", pattern="match line", output_mode="content", glob="many.txt", head_limit=99999))) == 300, "the limit is capped at 500"
    assert "[output cut" in code("grep", pattern="line", output_mode="content", path="src/lines.txt", head_limit=500)


def test_grep_errors_are_readable(code):
    with pytest.raises(ToolError, match="not a valid regular expression"):
        code("grep", pattern="(")
    with pytest.raises(ToolError, match="pattern is required"):
        code("grep")
    with pytest.raises(ToolError, match="output_mode must be"):
        code("grep", pattern="x", output_mode="everything")
    with pytest.raises(ToolError, match="context must be"):
        code("grep", pattern="x", context=99)


def test_glob_finds_files_by_pattern_in_path_order_and_skips_hidden_and_vendor_directories(code):
    assert lines(code("glob", pattern="**/*.py")) == ["src/app.py", "src/util.py"]
    assert lines(code("glob", pattern="*.md")) == ["README.md"]
    assert lines(code("glob", pattern="*.py", path="src")) == ["src/app.py", "src/util.py"]
    assert code("glob", pattern="**/*.zebra") == "no files match"
    assert "node_modules" not in code("glob", pattern="**/*.js") and "secret" not in code("glob", pattern="**/*.txt")
    assert "outside" not in code("glob", pattern="**/*.txt") and "inner.txt" not in code("glob", pattern="**/*.txt")


@pytest.mark.parametrize("pattern", ["../*", "/etc/*", "a/../../*", "", "  "])
def test_glob_refuses_patterns_that_climb_out(code, pattern):
    with pytest.raises(ToolError, match="relative"):
        code("glob", pattern=pattern)


def test_read_numbers_the_lines_and_pages_with_offset_and_limit(code):
    assert lines(code("read", path="docs/notes.md")) == ["     1\tnotes about the app", "     2\tTODO write more"]
    assert code("read", path="src/app.py", offset=8, limit=2) == (
        '     8\tasync def serve(port):\n     9\t    """Serve on a port."""\n... [5 more lines after line 9]')
    big = code("read", path="src/lines.txt")
    assert big.splitlines()[0].startswith("     1\tline 0 ") and big.endswith("... [output cut at 30000 characters; use offset and limit]")
    assert code("read", path="src/long.txt").count("x") == 2000 and "…" in code("read", path="src/long.txt")


def test_read_errors_are_readable_and_nothing_outside_the_root_can_be_read(code, tree):
    with pytest.raises(ToolError, match="no such file"):
        code("read", path="nope.txt")
    with pytest.raises(ToolError, match="is a directory"):
        code("read", path="src")
    with pytest.raises(ToolError, match="not a text file"):
        code("read", path="data/blob.bin")
    with pytest.raises(ToolError, match="past the end"):
        code("read", path="README.md", offset=99)
    with pytest.raises(ToolError, match="1 or more"):
        code("read", path="README.md", offset=0)
    for bad in ("../outside.txt", "/etc/passwd", f"{tree.parent}/outside.txt", "link_file", "link_dir/inner.txt", "src/../../outside.txt",
                "-rf", "a\x00b"):
        with pytest.raises(ToolError, match="outside the root|starts with '-'|not valid"):
            code("read", path=bad)


def test_read_refuses_a_file_over_the_size_limit(tmp_path):
    root = tmp_path / "big"
    root.mkdir()
    (root / "huge.txt").write_bytes(b"a\n" * 1_100_000)
    server = Code(root)
    try:
        with pytest.raises(ToolError, match="the limit is 2000000"):
            server("read", path="huge.txt")
    finally:
        server.close()


def test_ls_lists_one_directory_with_slashes_and_hides_noise(code):
    assert lines(code("ls")) == ["README.md", "data/", "docs/", "link_dir/", "link_file", "src/"]
    assert lines(code("ls", path="src")) == ["app.py", "lines.txt", "long.txt", "many.txt", "util.py"]
    for hidden in (".git", ".hidden", "node_modules", "__pycache__"):
        assert hidden not in code("ls")
    with pytest.raises(ToolError, match="no such directory"):
        code("ls", path="nowhere")
    with pytest.raises(ToolError, match="not a directory"):
        code("ls", path="README.md")
    with pytest.raises(ToolError, match="outside the root"):
        code("ls", path="..")
    with pytest.raises(ToolError, match="outside the root"):
        code("ls", path="link_dir")


def test_outline_lists_classes_functions_and_methods_with_line_numbers_and_first_doc_lines(code):
    assert lines(code("outline", path="src/app.py")) == [
        "     1  class App  # The application.", "     4    def run  # Run it.", "     8  async def serve  # Serve on a port.",
        "    13  def helper"]
    with pytest.raises(ToolError, match="Python file"):
        code("outline", path="README.md")
    with pytest.raises(ToolError, match="outside the root"):
        code("outline", path="../outside.txt")


def test_outline_reports_a_syntax_error_by_line(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "bad.py").write_text("def ok():\n    pass\n\ndef broken(:\n", encoding="utf-8")
    (root / "empty.py").write_text("x = 1\n", encoding="utf-8")
    server = Code(root)
    try:
        with pytest.raises(ToolError, match="syntax error at line 4"):
            server("outline", path="bad.py")
        assert server("outline", path="empty.py") == "(no classes or functions)"
    finally:
        server.close()


# --- ripgrep and the Python search agree ------------------------------------------------------------------------------
@pytest.mark.skipif(not HAS_RG, reason="ripgrep is not installed")
@pytest.mark.parametrize("arguments", [
    {"pattern": "def "}, {"pattern": "def ", "output_mode": "count"}, {"pattern": "def ", "output_mode": "content"},
    {"pattern": "HELPER", "case_insensitive": True, "output_mode": "content"}, {"pattern": "return", "glob": "*.py", "output_mode": "content", "context": 1},
    {"pattern": "TODO", "path": "src", "output_mode": "content", "line_numbers": False}, {"pattern": "match", "output_mode": "count"},
    {"pattern": "^class", "output_mode": "content"}, {"pattern": "zebra"}, {"pattern": "match line 1\\d\\b", "output_mode": "content"},
])
def test_ripgrep_and_the_python_search_give_the_same_answer(tree, arguments):
    with_rg, without = Code(tree), Code(tree, "--no-rg")
    try:
        assert with_rg("grep", **arguments) == without("grep", **arguments)
    finally:
        with_rg.close()
        without.close()


# --- nothing leaves the root, nothing reaches a shell -----------------------------------------------------------------
@pytest.mark.parametrize("arguments", [{"pattern": "match", "path": "../"}, {"pattern": "match", "path": "/etc"}, {"pattern": "match", "path": "link_dir"},
                                       {"pattern": "match", "path": "link_file"}, {"pattern": "match", "path": "-r"}, {"pattern": "x", "glob": "--pre=sh"},
                                       {"pattern": "x", "glob": "-x"}])
def test_grep_cannot_look_outside_the_root_or_take_options_from_a_path_or_glob(code, arguments):
    with pytest.raises(ToolError, match="outside the root|starts with '-'|glob is not valid"):
        code("grep", **arguments)


@pytest.mark.parametrize("pattern", ["--pre=sh", "--files", "-e foo", "--version", "-h", "--help", "--generate=man", "-f /etc/passwd"])
def test_a_pattern_that_looks_like_an_option_is_only_ever_a_pattern(code, pattern):
    assert code("grep", pattern=pattern) == "no matches"


def test_a_pattern_with_a_leading_dash_finds_the_text_it_names(code):
    assert lines(code("grep", pattern="--verbose")) == ["src/util.py"]


def test_a_negated_glob_excludes_files(code):
    assert "docs/notes.md" not in code("grep", pattern="TODO", glob="!*.md") and "src/util.py" in code("grep", pattern="TODO", glob="!*.md")


@pytest.mark.parametrize("command", ["echo a; rm x", "cat README.md | head", "wc -l README.md && ls", "cat README.md > out", "cat $HOME/x",
                                     "cat `id`", "head -n 3 README.md\nrm x", "cat (x)", "cat a\\ b", "wc -l README.md < /etc/passwd"])
def test_shell_syntax_is_refused_before_anything_runs(code, command):
    with pytest.raises(ToolError, match="does not allow"):
        code("bash", command=command)


@pytest.mark.parametrize("command", ["rm -rf /", "python -c 1", "sh -c ls", "curl http://x", "sudo cat README.md", "find . -delete", "env", "ls",
                                     "git commit -m x", "git push", "git config user.name x", "git checkout main", "git status", "git -c core.pager=sh log"])
def test_commands_outside_the_short_list_are_refused(code, command):
    with pytest.raises(ToolError, match="not allowed"):
        code("bash", command=command)


@pytest.mark.parametrize("command", ["cat ../outside.txt", "head -n 3 /etc/passwd", "wc -l /etc/passwd", "cat link_file", "tail -n 1 link_dir/inner.txt",
                                     "git ls-files ../x", "git blame -L 1,2 ../outside.txt"])
def test_bash_paths_must_stay_inside_the_root(code, command):
    with pytest.raises(ToolError, match="outside the root"):
        code("bash", command=command)


@pytest.mark.parametrize("command", ["cat -A README.md", "head -c 5 README.md", "wc --files0-from=x", "git log --output=x", "git log -p", "git log --format=%H",
                                     "git ls-files --others", "git blame --contents x README.md", "git log -n"])
def test_options_that_are_not_on_the_list_are_refused(code, command):
    with pytest.raises(ToolError):
        code("bash", command=command)


def test_the_allowed_commands_work(code):
    assert code("bash", command="pwd") == "."
    assert code("bash", command="wc -l README.md docs/notes.md").splitlines()[-1].split() == ["4", "total"]
    assert code("bash", command="head -n 1 docs/notes.md") == "notes about the app"
    assert code("bash", command="tail -n 1 docs/notes.md") == "TODO write more"
    assert code("bash", command="cat docs/notes.md") == "notes about the app\nTODO write more"
    assert len(code("bash", command="head -n 99999 src/lines.txt").splitlines()) <= 500, "the line count is clamped"
    with pytest.raises(ToolError, match="give at least one file"):
        code("bash", command="cat")
    with pytest.raises(ToolError, match="empty"):
        code("bash", command="   ")
    with pytest.raises(ToolError):
        code("bash", command="echo 'unclosed")


@pytest.mark.skipif(not (REPO / ".git").exists(), reason="not a checkout with history")
def test_read_only_git_commands_work_on_this_repository():
    server = Code(REPO)
    try:
        log = server("bash", command="git log --oneline -n 3")
        assert 1 <= len(log.splitlines()) <= 3
        assert server("bash", command="git ls-files src/aisdk/core/loop.py") == "src/aisdk/core/loop.py"
        assert len(server("bash", command="git blame -L 1,2 src/aisdk/core/loop.py").splitlines()) == 2
        assert len(server("bash", command="git log --oneline").splitlines()) <= 20, "an unlimited log is limited"
        with pytest.raises(ToolError, match="blame -L takes START,END"):
            server("bash", command="git blame -L 1 src/aisdk/core/loop.py")
        with pytest.raises(ToolError, match="needs a file"):
            server("bash", command="git blame")
        with pytest.raises(ToolError, match="not a number"):
            server("bash", command="git log -n x")
    finally:
        server.close()


def test_an_unknown_tool_and_missing_arguments_are_errors_the_client_reports(code):
    with pytest.raises(ToolError, match="unknown tool: nope"):
        code("nope")
    for name in ("read", "glob", "outline", "bash"):
        with pytest.raises(ToolError, match="is required"):
            code(name)


def test_nothing_in_the_tree_changed_after_all_those_calls(tree):
    assert (tree / "README.md").read_text(encoding="utf-8") == "# Demo project\nNothing here but a readme.\n"
    assert {p.name for p in tree.iterdir()} == {"README.md", "src", "docs", "data", ".hidden", ".git", "node_modules", "__pycache__",
                                                 "link_file", "link_dir"}, "no file was created in the root"
    assert (tree.parent / "outside.txt").read_text(encoding="utf-8") == "match outside the root\n"
