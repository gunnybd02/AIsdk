"""What the architecture tests read from the source: module names, the imports of a module, the source files of the package."""
import ast
from pathlib import Path
from typing import Iterator

SRC = Path(__file__).resolve().parents[2] / "src"
ROOT = SRC / "aisdk"
TESTS = Path(__file__).resolve().parents[1]


def module_name(path: Path) -> tuple[str, bool]:
    """(dotted module name, is a package __init__) of a source file."""
    parts = list(path.relative_to(SRC).with_suffix("").parts)
    is_package = parts[-1] == "__init__"
    if is_package:
        parts = parts[:-1]
    return ".".join(parts), is_package


def sources() -> Iterator[tuple[Path, str, bool]]:
    """Every source file of the package: (path, module name, is a package __init__)."""
    files = sorted(ROOT.rglob("*.py"))
    assert files, "no source found"
    for path in files:
        yield (path, *module_name(path))


def in_layer(module: str, layer: str) -> bool:
    """Whether a module is ``aisdk.<layer>`` or inside it."""
    return module == f"aisdk.{layer}" or module.startswith(f"aisdk.{layer}.")


def imported_modules(source: str, module: str, is_package: bool) -> list[str]:
    """Every module an import statement of this source names, relative imports resolved, imports inside functions too."""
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


def own_imports(source: str, module: str, is_package: bool, known: set[str]) -> set[str]:
    """The modules of the package this source imports, each resolved to a module that exists (``from a import b`` names the
    module ``a.b`` when there is one, else ``a``)."""
    package = module if is_package else module.rpartition(".")[0]
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names if alias.name in known}
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")
                base = base[: len(base) - (node.level - 1)]
                prefix = ".".join(base + ([node.module] if node.module else []))
            else:
                prefix = node.module or ""
            for alias in node.names:
                if f"{prefix}.{alias.name}" in known:
                    found.add(f"{prefix}.{alias.name}")
                elif prefix in known:
                    found.add(prefix)
    found.discard(module)
    return found
