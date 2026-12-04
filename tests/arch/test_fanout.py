"""Rule 7: a module of the core imports at most ``MAX_IMPORTS`` modules of the package. A module that needs many others is
doing several jobs, and every change near it reaches it.

Only the core is capped: ``config_loader``, the CLI and the registry put the parts together, and importing them all is their
job. The core modules that were over the cap when the rule came in are listed with the number they had; it may only go down.
"""
from archlib import in_layer, own_imports, sources

MAX_IMPORTS = 15

CEILINGS = {
    "aisdk.core.agent": 21,
    "aisdk.core.runner": 20,
}


def fan_out() -> dict[str, int]:
    files = list(sources())
    known = {module for _, module, _ in files}
    return {module: len(own_imports(path.read_text(encoding="utf-8"), module, is_package, known))
            for path, module, is_package in files if in_layer(module, "core")}


def test_no_core_module_imports_more_modules_than_allowed():
    over = {m: n for m, n in fan_out().items() if n > CEILINGS.get(m, MAX_IMPORTS)}
    assert not over, f"core modules importing more than {MAX_IMPORTS} modules of the package (or over their ceiling): {over}"


def test_every_ceiling_is_still_needed():
    current = fan_out()
    for module, ceiling in CEILINGS.items():
        assert ceiling > MAX_IMPORTS and current[module] > MAX_IMPORTS, f"{module} is back under the cap: take it off CEILINGS"


def test_the_count_is_of_distinct_modules_of_the_package():
    known = {"aisdk.core.a", "aisdk.core.b", "aisdk.contract", "aisdk.contract.usage"}
    source = "import json\nfrom aisdk.core.b import X, Y\nfrom aisdk.contract.usage import Usage\nfrom aisdk.contract import Budget\n"
    assert own_imports(source, "aisdk.core.a", False, known) == {"aisdk.core.b", "aisdk.contract.usage", "aisdk.contract"}
