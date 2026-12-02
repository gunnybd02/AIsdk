"""Mock tools shaped like the tools a coding assistant has (read, write, edit, list, search, a shell), on a file system that
lives in memory, plus two small deterministic ones. They never touch the real disk, the network or a real shell, so a test
that lets a real model call them cannot do harm.

    workspace = MockWorkspace({"notes/todo.txt": "buy milk\\n"})
    tools = claude_like_tools(workspace)     # a list of tools an Agent can take

Every path is inside the workspace: ``..``, absolute paths and empty paths are refused. ``bash`` runs only the few commands it
knows (``echo``, ``cat``, ``ls``, ``pwd``, ``wc``), and ``;``, ``|``, ``&``, ``>``, ``<``, ``$`` and backticks are refused.
"""
import ast
import hashlib
import operator
import re
import shlex
from typing import Any, Awaitable, Callable, Mapping, Optional

from aisdk.contract.errors import ToolError
from aisdk.contract.model import ToolSpec

Handler = Callable[[dict[str, Any]], Awaitable[str]]
ROOT = "/workspace"


class MockTool:
    """A tool made of a name, a schema and a function. Arguments are checked against the ``required`` and ``type`` of the schema."""

    def __init__(self, name: str, description: str, properties: Mapping[str, Mapping[str, Any]], required: tuple[str, ...],
                 handler: Handler) -> None:
        self._spec = ToolSpec(name=name, description=description,
                              input_schema={"type": "object", "properties": dict(properties), "required": list(required),
                                            "additionalProperties": False})
        self._handler = handler

    @property
    def spec(self) -> ToolSpec:
        return self._spec

    async def call(self, arguments: dict[str, Any]) -> str:
        schema = self._spec.input_schema
        for name in schema["required"]:
            if name not in arguments:
                raise ToolError(f"invalid arguments for {self._spec.name}: {name} is required")
        types = {"string": str, "integer": int}
        for name, value in arguments.items():
            wanted = schema["properties"].get(name)
            if wanted is None:
                raise ToolError(f"invalid arguments for {self._spec.name}: unexpected argument {name}")
            kind = types.get(wanted["type"])
            if kind is not None and (not isinstance(value, kind) or isinstance(value, bool)):
                raise ToolError(f"invalid arguments for {self._spec.name}: {name} must be a {wanted['type']}")
        return await self._handler(arguments)


class MockWorkspace:
    """A small file system in memory: ``{relative path: text}``. ``calls`` records every tool call made on it, in order."""

    def __init__(self, files: Optional[Mapping[str, str]] = None) -> None:
        self.files: dict[str, str] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        for path, text in (files or {}).items():
            self.files[self.clean(path)] = text

    @staticmethod
    def clean(path: str) -> str:
        """The path as a normal relative path inside the workspace, or ``ToolError``."""
        if not isinstance(path, str) or not path.strip() or "\x00" in path:
            raise ToolError("the path is empty")
        text = path.strip()
        if text.startswith(ROOT + "/"):
            text = text[len(ROOT) + 1:]
        elif text == ROOT:
            text = "."
        if text.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", text) or "\\" in text:
            raise ToolError(f"the path {path!r} is outside the workspace")
        parts = [p for p in text.split("/") if p not in ("", ".")]
        if ".." in parts:
            raise ToolError(f"the path {path!r} is outside the workspace")
        return "/".join(parts) or "."

    def listing(self, directory: str) -> list[str]:
        prefix = "" if directory == "." else directory + "/"
        names = set()
        for path in self.files:
            if path.startswith(prefix):
                head, _, rest = path[len(prefix):].partition("/")
                names.add(head + "/" if rest else head)
        return sorted(names)


# --- the tools --------------------------------------------------------------------------------------------------------
_SAFE_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
                ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_SAFE_UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos}


def _evaluate(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINARY:
        left, right = _evaluate(node.left), _evaluate(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 100 or abs(left) > 1e6):
            raise ToolError("calculator: that power is too large")
        return _SAFE_BINARY[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY:
        return _SAFE_UNARY[type(node.op)](_evaluate(node.operand))
    raise ToolError("calculator: only numbers and + - * / // % ** ( ) are allowed")


def calculator() -> MockTool:
    async def run(args: dict[str, Any]) -> str:
        try:
            value = _evaluate(ast.parse(args["expression"].strip(), mode="eval").body)
        except ZeroDivisionError:
            raise ToolError("calculator: division by zero") from None
        except SyntaxError:
            raise ToolError("calculator: that is not an arithmetic expression") from None
        return str(int(value)) if float(value).is_integer() else f"{value:.10g}"

    return MockTool("calculator", "Evaluate an arithmetic expression.", {"expression": {"type": "string"}}, ("expression",), run)


def get_weather() -> MockTool:
    """The same city always gets the same fake weather."""
    async def run(args: dict[str, Any]) -> str:
        city = args["city"].strip()
        if not city:
            raise ToolError("get_weather: the city is empty")
        seed = int(hashlib.sha256(city.lower().encode("utf-8")).hexdigest()[:8], 16)
        kinds = ["sunny", "cloudy", "rainy", "windy", "foggy"]
        return f"{city}: {kinds[seed % len(kinds)]}, {10 + seed % 20} C"

    return MockTool("get_weather", "Get the current weather of a city.", {"city": {"type": "string"}}, ("city",), run)


def claude_like_tools(workspace: MockWorkspace) -> list[MockTool]:
    """read_file, write_file, edit_file, list_dir, grep and bash on ``workspace``, plus ``calculator`` and ``get_weather``."""

    def note(name: str, args: dict[str, Any]) -> None:
        workspace.calls.append((name, dict(args)))

    async def read_file(args: dict[str, Any]) -> str:
        note("read_file", args)
        path = workspace.clean(args["path"])
        if path not in workspace.files:
            raise ToolError(f"read_file: no such file: {path}")
        lines = workspace.files[path].splitlines()
        start, limit = max(0, args.get("offset", 1) - 1), args.get("limit", 2000)
        return "\n".join(f"{i + 1}\t{line}" for i, line in enumerate(lines[start:start + limit], start))

    async def write_file(args: dict[str, Any]) -> str:
        note("write_file", args)
        path = workspace.clean(args["path"])
        if path == "." or any(p.startswith(path + "/") for p in workspace.files):
            raise ToolError(f"write_file: {path} is a directory")
        workspace.files[path] = args["content"]
        return f"wrote {len(args['content'])} characters to {path}"

    async def edit_file(args: dict[str, Any]) -> str:
        note("edit_file", args)
        path, old, new = workspace.clean(args["path"]), args["old_string"], args["new_string"]
        if path not in workspace.files:
            raise ToolError(f"edit_file: no such file: {path}")
        text = workspace.files[path]
        if not old:
            raise ToolError("edit_file: old_string is empty")
        if text.count(old) != 1:
            raise ToolError(f"edit_file: old_string matches {text.count(old)} times in {path}; it must match exactly once")
        workspace.files[path] = text.replace(old, new, 1)
        return f"edited {path}"

    async def list_dir(args: dict[str, Any]) -> str:
        note("list_dir", args)
        directory = workspace.clean(args.get("path", "."))
        names = workspace.listing(directory)
        if not names:
            raise ToolError(f"list_dir: no such directory: {directory}")
        return "\n".join(names)

    async def grep(args: dict[str, Any]) -> str:
        note("grep", args)
        try:
            pattern = re.compile(args["pattern"])
        except re.error as e:
            raise ToolError(f"grep: the pattern is not valid: {e}") from None
        base = workspace.clean(args.get("path", "."))
        hits = [f"{path}:{number}:{line}" for path, text in sorted(workspace.files.items())
                if base == "." or path == base or path.startswith(base + "/")
                for number, line in enumerate(text.splitlines(), 1) if pattern.search(line)]
        return "\n".join(hits[:100]) or "no matches"

    async def bash(args: dict[str, Any]) -> str:
        note("bash", args)
        command = args["command"]
        if re.search(r"[;|&<>$`\n]", command):
            raise ToolError("bash: this mock shell does not allow ; | & < > $ ` or several lines")
        try:
            words = shlex.split(command)
        except ValueError as e:
            raise ToolError(f"bash: {e}") from None
        if not words:
            raise ToolError("bash: the command is empty")
        name, rest = words[0], words[1:]
        if name == "echo":
            return " ".join(rest)
        if name == "pwd":
            return ROOT
        if name == "ls":
            return await list_dir({"path": rest[0] if rest else "."})
        if name == "cat" and rest:
            return "\n".join(workspace.files[workspace.clean(p)] if workspace.clean(p) in workspace.files
                             else _missing(p) for p in rest)
        if name == "wc" and len(rest) == 2 and rest[0] == "-l":
            path = workspace.clean(rest[1])
            if path not in workspace.files:
                _missing(rest[1])
            return f"{len(workspace.files[path].splitlines())} {path}"
        raise ToolError(f"bash: {name}: command not allowed in this mock shell (echo, cat, ls, pwd, wc -l)")

    def _missing(path: str) -> str:
        raise ToolError(f"bash: {path}: No such file")

    s = {"type": "string"}
    return [
        MockTool("read_file", "Read a text file; lines are numbered.", {"path": s, "offset": {"type": "integer"},
                                                                       "limit": {"type": "integer"}}, ("path",), read_file),
        MockTool("write_file", "Create or overwrite a file.", {"path": s, "content": s}, ("path", "content"), write_file),
        MockTool("edit_file", "Replace one exact piece of text in a file.", {"path": s, "old_string": s, "new_string": s},
                 ("path", "old_string", "new_string"), edit_file),
        MockTool("list_dir", "List a directory.", {"path": s}, (), list_dir),
        MockTool("grep", "Search the files for a regular expression.", {"pattern": s, "path": s}, ("pattern",), grep),
        MockTool("bash", "Run a shell command (a safe mock: echo, cat, ls, pwd, wc -l).", {"command": s}, ("command",), bash),
        calculator(),
        get_weather(),
    ]
