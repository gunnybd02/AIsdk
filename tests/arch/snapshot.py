"""The snapshot of the public API: the ``__all__`` of each public package and the JSON Schema of every contract type.

    python tests/arch/snapshot.py            # say whether the code still matches tests/data/public_api.json
    python tests/arch/snapshot.py --write    # write it again after a change to the API

The contract only grows: ``--write`` refuses a change that takes a name, a type or a field away, or makes a field required
that was not, unless ``--allow-breaking`` says it is meant. Either way the change shows in the diff of the data file, so a
reviewer sees every change to the API.
"""
import argparse
import hashlib
import importlib
import json
import sys
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[1] / "data" / "public_api.json"
PACKAGES = ("aisdk", "aisdk.contract", "aisdk.core", "aisdk.ports", "aisdk.testkit")


def current() -> dict[str, Any]:
    """The snapshot of the code as it is now."""
    from aisdk.contract import export_schemas

    names = {package: sorted(importlib.import_module(package).__all__) for package in PACKAGES}
    schemas = {}
    for name, schema in export_schemas().items():
        digest = hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()[:16]
        schemas[name] = {"hash": digest, "properties": sorted(schema.get("properties", {})),
                         "required": sorted(schema.get("required", []))}
    return {"names": names, "schemas": schemas}


def breaking(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """What the new snapshot takes away from the old one, or makes required that was not."""
    problems = []
    for package, names in old["names"].items():
        gone = sorted(set(names) - set(new["names"].get(package, ())))
        if gone:
            problems.append(f"{package} no longer exports {', '.join(gone)}")
    for name, schema in old["schemas"].items():
        if name not in new["schemas"]:
            problems.append(f"the contract type {name} is gone")
            continue
        now = new["schemas"][name]
        gone = sorted(set(schema["properties"]) - set(now["properties"]))
        if gone:
            problems.append(f"{name} lost the field(s) {', '.join(gone)}")
        required = sorted(set(now["required"]) - set(schema["required"]))
        if required:
            problems.append(f"{name} now requires {', '.join(required)}")
    return problems


def stored() -> dict[str, Any]:
    return json.loads(DATA.read_text(encoding="utf-8"))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--write", action="store_true", help="write the snapshot of the code as it is now")
    parser.add_argument("--allow-breaking", action="store_true", help="write it even if it takes something away")
    args = parser.parse_args(argv)
    now = current()
    old = stored() if DATA.exists() else None
    problems = breaking(old, now) if old else []
    if not args.write:
        print("the snapshot matches the code" if old == now else "the snapshot differs from the code: run with --write")
        return 0 if old == now else 1
    if problems and not args.allow_breaking:
        print("not written; the change is not only additive:\n  " + "\n  ".join(problems))
        return 1
    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(json.dumps(now, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {DATA}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    sys.exit(main(sys.argv[1:]))
