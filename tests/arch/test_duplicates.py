"""Rule 2: one piece of logic lives in one place. Two functions with the same body, in two places, are one function too many.

The body is compared as a syntax tree without its docstring, so a copy with other comments or spacing is still found. Bodies
under ``MIN_NODES`` nodes (a one-line delegation, ``return self._x``) are too small to count. The cap was 8 pairs when the
rule came in; they were merged, and the cap is now 0.
"""
import ast
import hashlib
from collections import defaultdict

from archlib import sources

MIN_NODES = 15
CAP = 0


def bodies(source: str, where: str) -> list[tuple[str, str]]:
    """(hash of the body, where) for every function of a source big enough to count."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = node.body
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
            body = body[1:]
        tree = ast.Module(body=body, type_ignores=[])
        if sum(1 for _ in ast.walk(tree)) < MIN_NODES:
            continue
        found.append((hashlib.sha256(ast.dump(tree).encode()).hexdigest(), f"{where}:{node.lineno} {node.name}"))
    return found


def duplicates(items: list[tuple[str, str]]) -> list[list[str]]:
    groups: dict[str, list[str]] = defaultdict(list)
    for digest, where in items:
        groups[digest].append(where)
    return sorted(sorted(places) for places in groups.values() if len(places) > 1)


def test_no_two_functions_of_the_package_have_the_same_body():
    items = [b for path, module, _ in sources() for b in bodies(path.read_text(encoding="utf-8"), module)]
    found = duplicates(items)
    assert len(found) <= CAP, "the same body in more than one place (keep one, call it from the others):\n" + "\n".join(
        " = ".join(group) for group in found)


def test_the_checker_finds_a_copy_with_another_docstring_and_ignores_small_bodies():
    one = 'def a(rows):\n    """One."""\n    total = 0\n    for r in rows:\n        total += r.cost * 2\n    return total\n'
    two = 'def b(rows):\n    """Another."""\n    total = 0\n    for r in rows:\n        total += r.cost * 2\n    return total\n'
    small = "def c(self):\n    return self._x\n\ndef d(self):\n    return self._x\n"
    assert duplicates(bodies(one, "m1") + bodies(two, "m2")) == [["m1:1 a", "m2:1 b"]]
    assert duplicates(bodies(small, "m3")) == []
