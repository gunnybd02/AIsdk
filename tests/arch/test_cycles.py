"""Rule 1: no import cycle between the modules of the package, counting imports made inside functions too.

An import moved into a function to dodge a cycle at load time still ties the two modules together; it only hides the cycle.
"""
from archlib import own_imports, sources


def import_graph() -> dict[str, set[str]]:
    files = list(sources())
    known = {module for _, module, _ in files}
    return {module: own_imports(path.read_text(encoding="utf-8"), module, is_package, known) for path, module, is_package in files}


def cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    """The strongly connected groups of more than one module (Tarjan), each sorted; a module importing itself counts too."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    found: list[list[str]] = []

    def visit(node: str) -> None:
        index[node] = low[node] = len(index)
        stack.append(node)
        on_stack.add(node)
        for nxt in sorted(graph.get(node, ())):
            if nxt not in index:
                visit(nxt)
                low[node] = min(low[node], low[nxt])
            elif nxt in on_stack:
                low[node] = min(low[node], index[nxt])
        if low[node] == index[node]:
            group = []
            while True:
                top = stack.pop()
                on_stack.discard(top)
                group.append(top)
                if top == node:
                    break
            if len(group) > 1 or node in graph.get(node, ()):
                found.append(sorted(group))

    for node in sorted(graph):
        if node not in index:
            visit(node)
    return found


def test_the_package_has_no_import_cycle():
    assert cycles(import_graph()) == []


def test_the_checker_finds_a_cycle_even_through_an_import_inside_a_function():
    known = {"aisdk.core.a", "aisdk.core.b", "aisdk.core.c"}
    graph = {
        "aisdk.core.a": own_imports("from aisdk.core.b import B", "aisdk.core.a", False, known),
        "aisdk.core.b": own_imports("from aisdk.core import c", "aisdk.core.b", False, known),
        "aisdk.core.c": own_imports("def f():\n    from aisdk.core.a import A\n", "aisdk.core.c", False, known),
    }
    assert cycles(graph) == [["aisdk.core.a", "aisdk.core.b", "aisdk.core.c"]]
    graph["aisdk.core.c"] = set()
    assert cycles(graph) == []
