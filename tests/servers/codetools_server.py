"""A code-reading MCP server shaped like the tools a coding assistant uses: grep (ripgrep), glob, read, ls, outline and a
read-only bash. Newline-delimited JSON-RPC on stdin and stdout, one request at a time, standard library only.

    python codetools_server.py ROOT [--no-rg]

It is read-only and locked in ``ROOT``: every path is resolved (symlinks included) and must stay inside it, no tool starts a shell,
the few commands of ``bash`` are checked word by word, and every answer is cut to a size a model can read. ``grep`` runs the real
``rg`` when there is one and a Python search with the same output when there is not (or with ``--no-rg``).
"""
import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_CHARS = 30_000
MAX_FILE_BYTES = 2_000_000
MAX_LINE_CHARS = 2_000
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules", ".mypy_cache", ".harness-export"}
RG = None if "--no-rg" in sys.argv else shutil.which("rg")
ROOT = Path(next((a for a in sys.argv[1:] if not a.startswith("--")), ".")).resolve()


class ToolFailure(Exception):
    """An error the model can read: it goes back as a result with ``isError``."""


# --- paths ------------------------------------------------------------------------------------------------------------
def inside(path: str) -> Path:
    """The real path of ``path`` (relative to the root), or ``ToolFailure`` if it is empty, odd, or leaves the root."""
    if not isinstance(path, str) or "\x00" in path:
        raise ToolFailure("the path is not valid")
    text = path.strip() or "."
    if text.startswith("-"):
        raise ToolFailure(f"the path {path!r} starts with '-': write ./{text} if that is the name")
    candidate = Path(text)
    real = (candidate if candidate.is_absolute() else ROOT / candidate).resolve()
    if real != ROOT and ROOT not in real.parents:
        raise ToolFailure(f"the path {path!r} is outside the root of this server")
    return real


def relative(path: Path) -> str:
    return "." if path == ROOT else path.relative_to(ROOT).as_posix()


def in_root(path: Path) -> bool:
    real = path.resolve()
    return real == ROOT or ROOT in real.parents


def walk(base: Path):
    """Every regular file under ``base`` that a person would call part of the project, in path order."""
    if base.is_file():
        yield base
        return
    for current, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            file = Path(current) / name
            if name.startswith(".") or (file.is_symlink() and not in_root(file)):
                continue
            yield file


def cut(text: str, hint: str = "") -> str:
    if len(text) <= MAX_CHARS:
        return text
    return text[:MAX_CHARS] + f"\n... [output cut at {MAX_CHARS} characters{'; ' + hint if hint else ''}]"


def limit_lines(lines: list[str], head_limit) -> str:
    head_limit = max(1, min(int(head_limit), 500))
    shown = lines[:head_limit]
    more = len(lines) - len(shown)
    return cut("\n".join(shown) + (f"\n... [{more} more lines: narrow the search or raise head_limit]" if more > 0 else ""))


# --- grep -------------------------------------------------------------------------------------------------------------
def grep(args: dict) -> str:
    pattern = args["pattern"]
    mode = args.get("output_mode", "files_with_matches")
    if mode not in ("content", "files_with_matches", "count"):
        raise ToolFailure("output_mode must be content, files_with_matches or count")
    base = inside(args.get("path", "."))
    ignore_case, numbers = bool(args.get("case_insensitive")), args.get("line_numbers", True)
    context = int(args.get("context", 0) or 0)
    if not 0 <= context <= 10:
        raise ToolFailure("context must be between 0 and 10")
    glob = args.get("glob")
    if glob is not None and (not isinstance(glob, str) or "\n" in glob or (glob.startswith("-") and not glob.startswith("-!"))):
        raise ToolFailure("glob is not valid")
    try:
        re.compile(pattern)
    except re.error as error:
        raise ToolFailure(f"the pattern is not a valid regular expression: {error}") from None
    search = _rg if RG else _python_grep
    lines = search(pattern, base, mode, ignore_case, numbers, context, glob)
    return limit_lines(lines, args.get("head_limit", 100)) if lines else "no matches"


def _rg(pattern, base, mode, ignore_case, numbers, context, glob) -> list[str]:
    command = [RG, "--no-config", "--color=never", "--no-heading", "--sort", "path", "--no-messages"]
    if mode == "files_with_matches":
        command.append("-l")
    elif mode == "count":
        command += ["-c", "--with-filename"]
    else:
        command += ["--with-filename", "-n" if numbers else "-N"] + ([f"-C{context}"] if context else [])
    if ignore_case:
        command.append("-i")
    for skipped in sorted(SKIP_DIRS):  # ripgrep only knows .gitignore: leave out what the Python search leaves out
        command += ["--glob", f"!{skipped}"]
    if glob:
        command += ["--glob", glob]
    command += ["-e", pattern, "--", "." if base == ROOT else relative(base)]
    done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=20, errors="replace",
                          env={**os.environ, "RIPGREP_CONFIG_PATH": ""})
    if done.returncode not in (0, 1):
        raise ToolFailure(f"rg failed: {done.stderr.strip()[:200]}")
    return [line[2:] if line.startswith("./") else line for line in done.stdout.splitlines()]


def _python_grep(pattern, base, mode, ignore_case, numbers, context, glob) -> list[str]:
    regex = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
    out: list[str] = []
    for file in walk(base):
        rel = relative(file)
        if glob:
            wanted_glob = glob[1:] if glob.startswith("!") else glob
            matched = fnmatch(rel, wanted_glob) or fnmatch(file.name, wanted_glob)
            if matched == glob.startswith("!"):
                continue
        try:
            if file.stat().st_size > MAX_FILE_BYTES:
                continue
            data = file.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:4096]:
            continue
        rows = data.decode("utf-8", "replace").splitlines()
        hits = [i for i, row in enumerate(rows) if regex.search(row)]
        if not hits:
            continue
        if mode == "files_with_matches":
            out.append(rel)
        elif mode == "count":
            out.append(f"{rel}:{len(hits)}")
        else:
            wanted = sorted({j for i in hits for j in range(max(0, i - context), min(len(rows), i + context + 1))})
            previous = None
            for j in wanted:
                if context and (previous is None and out or previous is not None and j != previous + 1):
                    out.append("--")  # like ripgrep: between groups of lines, and only when there is context
                sep = ":" if j in hits else "-"
                out.append(f"{rel}{sep}{j + 1}{sep}{rows[j]}" if numbers else f"{rel}{sep}{rows[j]}")
                previous = j
    return out


# --- glob, ls, read, outline ------------------------------------------------------------------------------------------
def glob_tool(args: dict) -> str:
    pattern = args["pattern"]
    if not isinstance(pattern, str) or not pattern.strip() or pattern.startswith("/") or ".." in Path(pattern).parts:
        raise ToolFailure("the glob pattern must be relative and may not contain '..'")
    base = inside(args.get("path", "."))
    if not base.is_dir():
        raise ToolFailure(f"{relative(base)} is not a directory")
    found = sorted(relative(p) for p in base.glob(pattern) if p.is_file() and in_root(p) and _shown(p))
    return limit_lines(found, 200) if found else "no files match"


def _shown(path: Path) -> bool:
    parts = path.relative_to(ROOT).parts
    return not any(p in SKIP_DIRS or p.startswith(".") for p in parts)


def ls(args: dict) -> str:
    target = inside(args.get("path", "."))
    if not target.is_dir():
        raise ToolFailure(f"{relative(target)} is not a directory" if target.exists() else f"no such directory: {args.get('path', '.')}")
    names = sorted(f"{p.name}/" if p.is_dir() else p.name for p in target.iterdir()
                   if p.name not in SKIP_DIRS and not p.name.startswith("."))
    return limit_lines(names, 500) if names else "(empty directory)"


def read(args: dict) -> str:
    target = inside(args["path"])
    if target.is_dir():
        raise ToolFailure(f"{relative(target)} is a directory: use ls")
    if not target.is_file():
        raise ToolFailure(f"no such file: {args['path']}")
    size = target.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ToolFailure(f"{relative(target)} is {size} bytes; the limit is {MAX_FILE_BYTES}: use grep")
    data = target.read_bytes()
    if b"\x00" in data[:4096]:
        raise ToolFailure(f"{relative(target)} is not a text file")
    offset, limit = int(args.get("offset", 1)), int(args.get("limit", 2000))
    if offset < 1 or limit < 1:
        raise ToolFailure("offset and limit must be 1 or more")
    rows = data.decode("utf-8", "replace").splitlines()
    chosen = rows[offset - 1: offset - 1 + min(limit, 2000)]
    if not chosen and rows:
        raise ToolFailure(f"{relative(target)} has {len(rows)} lines; offset {offset} is past the end")
    body = "\n".join(f"{n:>6}\t{row[:MAX_LINE_CHARS] + ('…' if len(row) > MAX_LINE_CHARS else '')}"
                     for n, row in enumerate(chosen, offset))
    last = offset - 1 + len(chosen)
    tail = f"\n... [{len(rows) - last} more lines after line {last}]" if last < len(rows) else ""
    return cut(body + tail, "use offset and limit")


def outline(args: dict) -> str:
    target = inside(args["path"])
    if not target.is_file() or target.suffix != ".py":
        raise ToolFailure("outline reads a Python file: give the path of a .py file")
    try:
        tree = ast.parse(target.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError as error:
        raise ToolFailure(f"{relative(target)} has a syntax error at line {error.lineno}: {error.msg}") from None
    rows: list[str] = []

    def add(node, depth):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                kind = "class" if isinstance(child, ast.ClassDef) else "async def" if isinstance(child, ast.AsyncFunctionDef) else "def"
                doc = (ast.get_docstring(child) or "").strip().splitlines()
                rows.append(f"{child.lineno:>6}  {'  ' * depth}{kind} {child.name}" + (f"  # {doc[0][:80]}" if doc else ""))
                add(child, depth + 1)

    add(tree, 0)
    return limit_lines(rows, 500) if rows else "(no classes or functions)"


# --- bash (read only, no shell) ---------------------------------------------------------------------------------------
_FORBIDDEN = re.compile(r"[;|&<>$`\n\\()]")
_VCS_ALLOWED = {"log": {"--oneline", "-n", "--stat", "--no-merges", "--since", "--author"}, "ls-files": set(), "blame": {"-L"}}


def _clamp(value: str, high: int) -> str:
    if not value.isdigit():
        raise ToolFailure(f"{value!r} is not a number")
    return str(min(int(value), high))


def bash(args: dict) -> str:
    command = args["command"]
    if not isinstance(command, str) or not command.strip():
        raise ToolFailure("the command is empty")
    if _FORBIDDEN.search(command):
        raise ToolFailure("this read-only shell does not allow ; | & < > $ ` \\ ( ) or several lines")
    try:
        words = shlex.split(command)
    except ValueError as error:
        raise ToolFailure(str(error)) from None
    name, rest = words[0], words[1:]
    if name == "pwd":
        return "."
    if name in ("wc", "head", "tail", "cat"):
        flags, paths, i = [], [], 0
        while i < len(rest):
            word = rest[i]
            if name in ("head", "tail") and word == "-n" and i + 1 < len(rest):
                flags += ["-n", _clamp(rest[i + 1], 500)]
                i += 2
                continue
            if name == "wc" and word in ("-l", "-w", "-c"):
                flags.append(word)
            elif word.startswith("-"):
                raise ToolFailure(f"{name}: the option {word} is not allowed")
            else:
                paths.append(str(inside(word)))
            i += 1
        if not paths:
            raise ToolFailure(f"{name}: give at least one file")
        done = subprocess.run([name, *flags, *paths], cwd=ROOT, capture_output=True, text=True, timeout=20, errors="replace")
        return cut((done.stdout or done.stderr).replace(str(ROOT) + "/", "").rstrip() or "(no output)")
    if name == "git" and rest and rest[0] in _VCS_ALLOWED:
        return _vcs(rest[0], rest[1:])
    raise ToolFailure(f"{name}: not allowed in this read-only shell (wc, head, tail, cat, pwd, git log|ls-files|blame)")


def _vcs(sub: str, rest: list[str]) -> str:
    allowed, argv, paths, i = _VCS_ALLOWED[sub], [], [], 0
    while i < len(rest):
        word = rest[i]
        if word in ("-n", "-L", "--since", "--author") and word in allowed and i + 1 < len(rest):
            value = rest[i + 1]
            if word == "-n":
                value = _clamp(value, 50)
            elif word == "-L" and not re.fullmatch(r"\d+,\d+", value):
                raise ToolFailure("blame -L takes START,END")
            elif word in ("--since", "--author") and (value.startswith("-") or len(value) > 60):
                raise ToolFailure(f"the value of {word} is not allowed")
            argv += [word, value]
            i += 2
        elif word in allowed:
            argv.append(word)
            i += 1
        elif word.startswith("-"):
            raise ToolFailure(f"git {sub}: the option {word} is not allowed")
        else:
            paths.append(str(inside(word)))
            i += 1
    if sub == "blame" and not paths:
        raise ToolFailure("git blame needs a file")
    if sub == "log" and "-n" not in argv:
        argv += ["-n", "20"]
    command = ["git", "--no-pager", sub, *argv, *(["--", *paths] if paths else [])]
    env = {**os.environ, "GIT_PAGER": "cat", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"}
    done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=20, errors="replace", env=env)
    text = (done.stdout if done.returncode == 0 else done.stderr).strip()
    if done.returncode != 0:
        raise ToolFailure(f"git {sub} failed: {text[:200]}")
    return limit_lines(text.splitlines(), 500) if text else "(no output)"


# --- the protocol -----------------------------------------------------------------------------------------------------
def schema(properties: dict, required: tuple = ()) -> dict:
    return {"type": "object", "properties": properties, "required": list(required)}


S, N, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}  # string, number, boolean
TOOLS = {
    "grep": (grep, "Search file contents with ripgrep. output_mode: files_with_matches (default), content (matching lines with "
                   "path:line:text) or count. Use glob to restrict files, context for lines around a match.",
             schema({"pattern": S, "path": S, "glob": S, "output_mode": {"type": "string", "enum": ["content", "files_with_matches", "count"]},
                     "case_insensitive": B, "line_numbers": B, "context": N, "head_limit": N}, ("pattern",))),
    "glob": (glob_tool, "Find files by glob pattern such as **/*.py. Paths are relative to the root.",
             schema({"pattern": S, "path": S}, ("pattern",))),
    "read": (read, "Read a text file with line numbers. offset is the first line (1-based) and limit how many lines (default 2000).",
             schema({"path": S, "offset": N, "limit": N}, ("path",))),
    "ls": (ls, "List a directory; directories end with /.", schema({"path": S})),
    "outline": (outline, "List the classes and functions of a Python file with their line numbers.", schema({"path": S}, ("path",))),
    "bash": (bash, "Run a read-only command: wc, head, tail, cat, pwd, git log, git ls-files, git blame. No shell: no pipes, no redirects.",
             schema({"command": S}, ("command",))),
}


def send(message: dict) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def call(name: str, arguments: dict) -> dict:
    function = TOOLS[name][0]
    for key in TOOLS[name][2]["required"]:
        if key not in arguments:
            return {"content": [{"type": "text", "text": f"{name}: {key} is required"}], "isError": True}
    try:
        return {"content": [{"type": "text", "text": function(arguments)}]}
    except ToolFailure as error:
        return {"content": [{"type": "text", "text": f"{name}: {error}"}], "isError": True}
    except (ValueError, TypeError, OSError, subprocess.TimeoutExpired) as error:
        return {"content": [{"type": "text", "text": f"{name}: failed: {type(error).__name__}: {error}"}], "isError": True}


def main() -> None:
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict):
            continue
        method, request_id = message.get("method"), message.get("id")
        params = message.get("params") or {}
        if method == "initialize":
            asked = params.get("protocolVersion")
            send({"jsonrpc": "2.0", "id": request_id, "result": {
                "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0], "capabilities": {"tools": {}},
                "serverInfo": {"name": "codetools", "version": "1"}}})
        elif method == "tools/list":
            tools = [{"name": n, "description": d, "inputSchema": s, "annotations": {"readOnlyHint": True}}
                     for n, (_, d, s) in TOOLS.items()]
            send({"jsonrpc": "2.0", "id": request_id, "result": {"tools": tools}})
        elif method == "tools/call":
            if params.get("name") not in TOOLS:
                send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": f"unknown tool: {params.get('name')}"}})
            else:
                send({"jsonrpc": "2.0", "id": request_id, "result": call(params["name"], params.get("arguments") or {})})
        elif method == "ping" and request_id is not None:
            send({"jsonrpc": "2.0", "id": request_id, "result": {}})
        elif method is not None and request_id is not None:
            send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "method not found"}})


if __name__ == "__main__":
    main()
