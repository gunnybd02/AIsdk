"""The architecture rules, checked on the source of every module (plan: ports and adapters).

contract imports nothing else of aisdk. ports see contract. core sees contract and ports, and never an adapter.
testkit sees contract and ports. adapters see contract, ports and the pure helpers of core: the cache rules and the
function tool. The top of the package (registry, config_loader, cli, __init__) puts the parts together and may import anything.
"""
from archlib import imported_modules, sources

ALLOWED = {
    "contract": ("aisdk.contract",),
    "ports": ("aisdk.contract", "aisdk.ports"),
    "core": ("aisdk.contract", "aisdk.ports", "aisdk.core"),
    "testkit": ("aisdk.contract", "aisdk.ports", "aisdk.testkit"),
    "adapters": ("aisdk.contract", "aisdk.ports", "aisdk.adapters", "aisdk.core.cache", "aisdk.core.tools"),
}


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
    for path, module, is_package in sources():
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
    assert not violations("from aisdk.core.tools import function_tool", "aisdk.adapters.skills")
    assert violations("from aisdk.core.agent import Agent", "aisdk.adapters.skills")
    assert not violations("from aisdk.core.agent import Agent", "aisdk.config_loader")
    assert violations("from aisdk.core.agent import Agent", "aisdk.testkit.fake_model")
