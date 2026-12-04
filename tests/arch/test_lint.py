"""Rule 10: ruff finds nothing in src and tests, mypy in strict mode finds nothing in contract and ports (settings in
pyproject.toml), and two counts may only go down: public functions without a docstring, and uses of ``Any``.

ruff and mypy come with the ``dev`` extra. On a machine without them these tests are skipped; in CI (``CI`` set) a missing
tool is a failure, so the checks cannot quietly stop running there.
"""
import ast
import importlib.util
import os
import shutil
import subprocess
import sys

import pytest
from archlib import ROOT, SRC

REPO = SRC.parent
NO_DOCSTRING_CEILING = 129
ANY_CEILING = 209


def need(found: bool, name: str) -> None:
    if not found:
        if os.environ.get("CI"):
            pytest.fail(f"{name} is not installed; the dev extra brings it")
        pytest.skip(f"{name} is not installed (pip install -e '.[dev]')")


def test_ruff_finds_nothing():
    ruff = shutil.which("ruff")
    need(ruff is not None, "ruff")
    done = subprocess.run([ruff, "check", "--no-cache", "src", "tests"], cwd=REPO, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr


def test_mypy_strict_finds_nothing_in_contract_and_ports():
    need(importlib.util.find_spec("mypy") is not None, "mypy")
    done = subprocess.run([sys.executable, "-m", "mypy", "--cache-dir", os.devnull], cwd=REPO, capture_output=True, text=True,
                          timeout=300)
    assert done.returncode == 0, done.stdout + done.stderr


def counts() -> tuple[int, int]:
    """(public functions without a docstring, uses of the name ``Any``) in the package."""
    no_docstring = uses_of_any = 0
    for path in ROOT.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                no_docstring += ast.get_docstring(node) is None
            elif isinstance(node, ast.Name) and node.id == "Any":
                uses_of_any += 1
    return no_docstring, uses_of_any


def test_public_functions_without_a_docstring_and_uses_of_any_do_not_grow():
    no_docstring, uses_of_any = counts()
    assert no_docstring <= NO_DOCSTRING_CEILING, f"{no_docstring} public functions have no docstring (at most {NO_DOCSTRING_CEILING})"
    assert uses_of_any <= ANY_CEILING, f"Any is used {uses_of_any} times (at most {ANY_CEILING}); give the type"
