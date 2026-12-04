"""Rule 6: the core does no I/O of its own. Time, chance, files, processes and the network come through a port or an adapter.

A core module that needs the time takes a ``Clock``; one that needs chance takes a function that gives it (see
``ports.clock.random_jitter``); reading files is an adapter's job. The few exceptions are listed with their reason, and the
list may only get shorter.
"""
import ast

from archlib import in_layer, sources

BANNED = {"time", "random", "os", "pathlib", "subprocess", "socket", "shutil", "tempfile", "importlib", "uuid", "urllib",
          "http", "threading", "glob", "io"}

ALLOWED = {
    ("aisdk.core.cache.capabilities", "importlib"): "reads rules.json, data shipped inside the package, once when the rules are built",
    ("aisdk.core.cache.capabilities", "pathlib"): "the rules file a caller names in place of the shipped one",
    ("aisdk.core.runner", "uuid"): "the id of a new run: it must be unique, nothing depends on its value",
    ("aisdk.core.memory", "uuid"): "the id of a new memory item: it must be unique, nothing depends on its value",
}


def banned_imports(source: str) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            found.add(node.module.split(".")[0])
    return found & BANNED


def core_io() -> set[tuple[str, str]]:
    return {(module, name) for path, module, _ in sources() if in_layer(module, "core")
            for name in banned_imports(path.read_text(encoding="utf-8"))}


def test_core_modules_import_nothing_that_does_io_except_the_listed_ones():
    extra = core_io() - set(ALLOWED)
    assert not extra, "core modules doing their own I/O (take a port, or move the part to an adapter): " + ", ".join(
        f"{m} imports {n}" for m, n in sorted(extra))


def test_the_list_of_exceptions_only_names_imports_that_are_still_there():
    gone = set(ALLOWED) - core_io()
    assert not gone, f"these exceptions are not needed any more; take them off the list: {sorted(gone)}"


def test_the_checker_sees_time_random_and_files():
    assert banned_imports("import time\nfrom random import uniform\nfrom pathlib import Path\nimport json") == {"time", "random", "pathlib"}
    assert banned_imports("from importlib import resources\nimport os.path") == {"importlib", "os"}
    assert banned_imports("from . import loop\nimport asyncio") == set()
