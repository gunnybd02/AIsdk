"""Rule 8: the public API is a snapshot in ``tests/data/public_api.json``, so every change to it shows in review, and the
contract only grows. ``python tests/arch/snapshot.py --write`` writes the snapshot again after a change that is meant."""
import importlib
import inspect
import pkgutil

from pydantic import BaseModel

import aisdk.contract
from aisdk.contract import EventBase, Frozen, export_schemas
from snapshot import breaking, current, stored

FIX = "if the change is meant, run: python tests/arch/snapshot.py --write"


def test_nothing_the_snapshot_holds_was_taken_away_or_made_required():
    problems = breaking(stored(), current())
    assert not problems, "the contract only grows:\n" + "\n".join(problems)


def test_the_public_api_is_the_snapshot():
    old, now = stored(), current()
    for package in sorted(set(old["names"]) | set(now["names"])):
        assert now["names"].get(package) == old["names"].get(package), f"the names {package} exports changed; {FIX}"
    changed = sorted(n for n in set(old["schemas"]) | set(now["schemas"]) if old["schemas"].get(n) != now["schemas"].get(n))
    assert not changed, f"the schema of {', '.join(changed)} changed; {FIX}"


def test_every_model_defined_in_the_contract_modules_is_exported():
    defined = set()
    for info in pkgutil.iter_modules(aisdk.contract.__path__):
        module = importlib.import_module(f"aisdk.contract.{info.name}")
        defined |= {name for name, value in inspect.getmembers(module, inspect.isclass)
                    if issubclass(value, BaseModel) and value.__module__ == module.__name__ and value not in (Frozen, EventBase)}
    missing = defined - set(export_schemas())
    assert not missing, f"import these in aisdk/contract/__init__.py and add them to __all__: {sorted(missing)}"


def test_the_check_sees_a_lost_field_a_new_required_field_a_lost_type_and_a_lost_name():
    old = {"names": {"aisdk": ["Agent", "Budget"]},
           "schemas": {"Usage": {"hash": "a", "properties": ["cost", "tokens"], "required": ["tokens"]},
                       "Price": {"hash": "b", "properties": ["input"], "required": []}}}
    grown = {"names": {"aisdk": ["Agent", "Budget", "New"]},
             "schemas": {"Usage": {"hash": "c", "properties": ["cost", "tokens", "extra"], "required": ["tokens"]},
                         "Price": {"hash": "b", "properties": ["input"], "required": []},
                         "Fresh": {"hash": "d", "properties": ["x"], "required": ["x"]}}}
    assert breaking(old, grown) == []
    shrunk = {"names": {"aisdk": ["Agent"]},
              "schemas": {"Usage": {"hash": "e", "properties": ["tokens"], "required": ["tokens", "tokens2"]}}}
    assert breaking(old, shrunk) == ["aisdk no longer exports Budget", "Usage lost the field(s) cost",
                                     "Usage now requires tokens2", "the contract type Price is gone"]
