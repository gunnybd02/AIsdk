"""The architecture rules, checked on the source of every module (plan: ports and adapters).

contract imports nothing else of aisdk. ports see contract. core sees contract and ports, and never an adapter.
testkit sees contract and ports. adapters see contract, ports and the pure cache helpers of core. The top of the
package (registry, config_loader, cli, __init__) puts the parts together and may import anything.
"""
import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
ROOT = SRC / "aisdk"

ALLOWED = {
    "contract": ("aisdk.contract",),
    "ports": ("aisdk.contract", "aisdk.ports"),
    "core": ("aisdk.contract", "aisdk.ports", "aisdk.core"),
    "testkit": ("aisdk.contract", "aisdk.ports", "aisdk.testkit"),
    "adapters": ("aisdk.contract", "aisdk.ports", "aisdk.adapters", "aisdk.core.cache"),
}


def module_name(path: Path) -> tuple[str, bool]:
    """(dotted module name, is a package __init__) of a source file."""
    parts = list(path.relative_to(SRC).with_suffix("").parts)
    is_package = parts[-1] == "__init__"
    if is_package:
        parts = parts[:-1]
    return ".".join(parts), is_package


def imported_modules(source: str, module: str, is_package: bool) -> list[str]:
    """Every module an import statement of this source names, relative imports resolved."""
    package = module if is_package else module.rpartition(".")[0]
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")
                base = base[: len(base) - (node.level - 1)]
                prefix = ".".join(base + ([node.module] if node.module else []))
            else:
                prefix = node.module or ""
            found.append(prefix)
            found += [f"{prefix}.{alias.name}" for alias in node.names if prefix == "aisdk"]
    return found


def violations(source: str, module: str, is_package: bool = False) -> list[str]:
    """The imports of ``module`` that its layer does not allow."""
    parts = module.split(".")
    layer = parts[1] if len(parts) > 1 else ""
    allowed = ALLOWED.get(layer)
    if allowed is None:
        return []
    bad = []
    for target in imported_modules(source, module, is_package):
        if not (target == "aisdk" or target.startswith("aisdk.")):
            continue
        if target == "aisdk" or not any(target == ok or target.startswith(ok + ".") for ok in allowed):
            bad.append(f"{module} imports {target}")
    return bad


def test_every_module_keeps_to_the_rules_of_its_layer():
    problems = []
    files = sorted(ROOT.rglob("*.py"))
    assert files, "no source found"
    for path in files:
        module, is_package = module_name(path)
        problems += violations(path.read_text(encoding="utf-8"), module, is_package)
    assert not problems, "\n".join(problems)


def test_the_checker_catches_a_core_module_that_imports_an_adapter():
    assert violations("from aisdk.adapters.anthropic import X", "aisdk.core.loop")
    assert violations("import aisdk.adapters", "aisdk.core.loop")
    assert violations("from ..adapters import anthropic", "aisdk.core.loop")
    assert violations("from aisdk import adapters", "aisdk.core.loop")


def test_the_checker_catches_a_contract_module_that_imports_anything_else_of_aisdk():
    assert violations("from aisdk.ports.model import ModelProvider", "aisdk.contract.model")
    assert violations("from aisdk.core import loop", "aisdk.contract.events")
    assert not violations("from aisdk.contract.messages import Frozen", "aisdk.contract.model")
    assert not violations("from .messages import Frozen", "aisdk.contract.model")
    assert not violations("from . import errors", "aisdk.contract", is_package=True)


def test_the_checker_lets_the_allowed_imports_through():
    assert not violations("from aisdk.ports.model import ModelProvider", "aisdk.core.runner")
    assert not violations("import json\nfrom pydantic import BaseModel", "aisdk.contract.messages")
    assert violations("from aisdk.core.loop import step", "aisdk.adapters.anthropic")
    assert not violations("from aisdk.core.cache.normalize import usage", "aisdk.adapters.anthropic")
    assert not violations("from aisdk.core.agent import Agent", "aisdk.config_loader")
    assert violations("from aisdk.core.agent import Agent", "aisdk.testkit.fake_model")
