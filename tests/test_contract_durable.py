"""The contract of durable runs: checkpoints, pending approvals, pause and resume. Data written before them still reads."""
import json

import pytest
from pydantic import TypeAdapter, ValidationError

from aisdk.contract import (
    AgentConfig, DurableConfig, Event, Message, PendingApproval, RunCheckpoint, RunPaused, RunResult, RunResumed,
    ToolCallPart, ToolResultPart, Usage, export_schemas,
)

NEW_MODELS = [DurableConfig, PendingApproval, RunCheckpoint, RunPaused, RunResumed]


def checkpoint(**kw):
    base = dict(run_id="r1", version=1, status="running", messages=(Message.user("hi"),))
    return RunCheckpoint(**{**base, **kw})


def test_the_types_that_grew_only_gained_optional_things_and_old_data_still_reads():
    schemas = export_schemas()
    config = schemas["AgentConfig"]
    assert "durable" in config["properties"] and config["required"] == ["model"]
    assert "pending" in schemas["RunResult"]["properties"]
    assert "paused" in json.dumps(schemas["RunResult"]["properties"]["stop"])
    assert AgentConfig.model_validate({"model": "a/b"}).durable == DurableConfig()
    assert "paused" not in json.dumps(schemas["RunFinished"]), "RunFinished keeps its first schema"


def test_an_older_result_still_reads_and_a_paused_result_can_carry_what_it_waits_for():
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
