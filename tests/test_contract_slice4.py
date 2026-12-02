"""Slice 4 adds types to the contract. Nothing written by slices 1 to 3 may stop being readable."""
import hashlib
import json

import pytest
from pydantic import TypeAdapter, ValidationError

from aisdk.contract import (
    AgentConfig, DurableConfig, Event, Message, PendingApproval, RunCheckpoint, RunPaused, RunResult, RunResumed,
    ToolCallPart, ToolResultPart, Usage, export_schemas,
)
from test_contract_slice2 import SLICE1_HASHES
from test_contract_slice3 import SLICE2_HASHES

# Short hashes of the JSON Schema of the types slice 3 added, taken at the end of slice 3.
SLICE3_HASHES = {
    "SessionConfig": "d35703eff8bf7653", "ContextConfig": "8fc0ab3de363018e", "MemoryConfig": "f923d8374f2c60f5",
    "InstructionsConfig": "83bc06680daecb17", "SessionLoaded": "9985fc7e6ce069ab",
    "ContextCompacted": "6d1b7d21536a095e", "MemoryRecalled": "6d958e684ee62c07", "MemoryItem": "4c04a9e779b23344",
}  # ``Session`` embeds ``Message``, which slice 5 grew with an optional field: see tests/test_contract_slice5.py
NEW_MODELS = [DurableConfig, PendingApproval, RunCheckpoint, RunPaused, RunResumed]


def _hash(schema) -> str:
    return hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()[:16]


def checkpoint(**kw):
    base = dict(run_id="r1", version=1, status="running", messages=(Message.user("hi"),))
    return RunCheckpoint(**{**base, **kw})


def test_types_from_slices_1_to_3_that_did_not_grow_have_the_same_schema():
    schemas = export_schemas()
    for name, expected in {**SLICE1_HASHES, **SLICE2_HASHES, **SLICE3_HASHES}.items():
        assert _hash(schemas[name]) == expected, f"{name} changed"


def test_the_types_that_grew_only_gained_optional_things_and_old_data_still_reads():
    schemas = export_schemas()
    config = schemas["AgentConfig"]
    assert "durable" in config["properties"] and config["required"] == ["model"]
    assert "pending" in schemas["RunResult"]["properties"]
    assert "paused" in json.dumps(schemas["RunResult"]["properties"]["stop"])
    assert AgentConfig.model_validate({"model": "a/b"}).durable == DurableConfig()
    assert "paused" not in json.dumps(schemas["RunFinished"]), "RunFinished keeps its slice 1 schema"


def test_a_slice_3_result_still_reads_and_a_paused_result_can_carry_what_it_waits_for():
    old = {"run_id": "r", "stop": "completed", "text": "x", "usage": Usage().model_dump(), "steps": 1, "messages": [],
           "events": []}
    assert RunResult.model_validate(old).pending == ()
    call = ToolCallPart(id="c1", name="send", arguments={"to": "a"})
    paused = RunResult(run_id="r", stop="paused", text="", usage=Usage(), steps=1, messages=(),
                       events=(), pending=(PendingApproval(call=call, reason="sends mail"),))
    assert RunResult.model_validate_json(paused.model_dump_json()) == paused


def test_the_new_events_are_part_of_the_event_union_and_round_trip():
    adapter = TypeAdapter(Event)
    for event in (RunResumed(from_step=2, skipped=1, rerun=0, failed=1), RunPaused(call_ids=("c1", "c2"))):
        assert adapter.validate_json(adapter.dump_json(event)) == event


def test_durable_config_defaults_to_off_and_unfinished_calls_fail_rather_than_repeat():
    config = DurableConfig()
    assert config.dir is None and config.unfinished == "fail"
    with pytest.raises(ValidationError):
        DurableConfig(unfinished="sometimes")
    with pytest.raises(ValidationError):
        DurableConfig(directory="x")


def test_a_checkpoint_goes_through_json_without_losing_anything():
    call = ToolCallPart(id="c1", name="send", arguments={"to": "ä"})
    original = checkpoint(
        status="paused", steps=3, elapsed_s=1.5, usage=Usage(input_tokens=5, output_tokens=2, cost_usd=0.1),
        messages=(Message.user("go"), Message(role="assistant", content=(call,))),
        done_results={"c0": ToolResultPart(call_id="c0", content="ok ✓")}, started=("c2",),
        pending=(PendingApproval(call=call, reason="r"),), task="go", session_id="s", updated_at=12.0)
    again = RunCheckpoint.model_validate_json(original.model_dump_json())
    assert again == original and again.done_results["c0"].content == "ok ✓"


@pytest.mark.parametrize("bad", [{"version": 0}, {"status": "dead"}, {"steps": -1}, {"elapsed_s": -1.0}, {"extra": 1}])
def test_a_checkpoint_with_a_wrong_value_or_an_unknown_key_is_refused(bad):
    with pytest.raises(ValidationError):
        checkpoint(**bad)


def test_every_new_type_is_exported_in_the_schema_list():
    names = set(export_schemas())
    assert {"DurableConfig", "PendingApproval", "RunCheckpoint", "RunPaused", "RunResumed"} <= names
