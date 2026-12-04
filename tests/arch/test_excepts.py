"""Rule 9: a broad ``except`` (``Exception``, ``BaseException`` or a bare one) only at a boundary, and every one has its reason
written here. A broad catch elsewhere hides bugs; at a boundary it is what keeps one broken part from taking the rest down.

The list was 13 places when the rule came in; merging the file stores made it 11. It may only get shorter.
"""
import ast

from archlib import sources

ALLOWED = {
    ("aisdk.adapters._files", "_replace"): "removes the temporary file whatever went wrong, then raises it again",
    ("aisdk.adapters.mcp", "start"): "stops the server process whatever went wrong while starting, then raises it again",
    ("aisdk.adapters.mcp", "close"): "closing the server's input must not stop the steps that end the process",
    ("aisdk.config_loader", "output_spec"): "a type pydantic cannot read fails in many ways; all become one ConfigError",
    ("aisdk.core.approval", "ask"): "an approver that breaks must never become a yes: the call is refused",
    ("aisdk.core.runner", "publish"): "a broken tracer must not stop the run",
    ("aisdk.core.runner", "_one_call"): "a middleware that fails must not take the other tool calls of the batch down",
    ("aisdk.core.runner", "_run_tool"): "a tool that fails becomes an error result the model reads, not a crash of the run",
    ("aisdk.core.runner", "_drive"): "a cleanup that fails must not hide the cancel being handled",
    ("aisdk.core.subagents", "call"): "a child agent that fails becomes an error result of the parent's call",
    ("aisdk.registry", "create"): "an adapter package that fails to load, in any way, becomes one ConfigError",
}


def broad_excepts(source: str) -> list[tuple[str, int]]:
    """(enclosing function, line) of every broad ``except`` in a source."""
    found: list[tuple[str, int]] = []

    def is_broad(kind) -> bool:
        if kind is None:
            return True
        names = kind.elts if isinstance(kind, ast.Tuple) else [kind]
        return any(isinstance(n, ast.Name) and n.id in ("Exception", "BaseException") for n in names)

    def walk(node, function: str) -> None:
        for child in ast.iter_child_nodes(node):
            inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else function
            if isinstance(child, ast.ExceptHandler) and is_broad(child.type):
                found.append((function, child.lineno))
            walk(child, inner)

    walk(ast.parse(source), "<module>")
    return found


def places() -> dict[tuple[str, str], list[int]]:
    found: dict[tuple[str, str], list[int]] = {}
    for path, module, _ in sources():
        for function, line in broad_excepts(path.read_text(encoding="utf-8")):
            found.setdefault((module, function), []).append(line)
    return found


def test_every_broad_except_is_at_a_listed_boundary():
    extra = {f"{m}.{f} (line {', '.join(map(str, lines))})" for (m, f), lines in places().items() if (m, f) not in ALLOWED}
    assert not extra, "catch the errors you expect, or add the place to ALLOWED with its reason: " + ", ".join(sorted(extra))


def test_every_listed_boundary_still_has_its_except_and_a_reason():
    current = places()
    gone = [key for key in ALLOWED if key not in current]
    assert not gone, f"take these off the list: {gone}"
    assert all(len(reason) > 20 for reason in ALLOWED.values())


def test_the_checker_sees_bare_broad_and_tuple_excepts_and_lets_narrow_ones_through():
    source = """
def a():
    try: pass
    except Exception: pass
def b():
    try: pass
    except: pass
def c():
    try: pass
    except (ValueError, BaseException): pass
def d():
    try: pass
    except (ValueError, KeyError): pass
"""
    assert [f for f, _ in broad_excepts(source)] == ["a", "b", "c"]
