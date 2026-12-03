"""Slice 10 adds to the contract and changes nothing: the output configuration, two fields of a model request, the run's output
and a stop for an output that never fit, two events. Old data still reads."""
import json

import pytest
from pydantic import BaseModel, ValidationError

from aisdk.contract import (
    AgentConfig, Event, ModelRequest, OutputAccepted, OutputConfig, OutputRejected, RunFinished, RunResult, Usage, export_schemas,
)
from pydantic import TypeAdapter


def test_the_output_configuration_takes_its_shape_one_way_with_safe_defaults():
    config = OutputConfig(json_schema={"type": "object"})
    assert (config.mode, config.name, config.max_retries) == ("tool", "final_result", 2) and "Call it once" in config.description
    assert OutputConfig(model="shop.models:Invoice").model == "shop.models:Invoice"
    assert OutputConfig(schema_file="invoice.json", mode="prompted").mode == "prompted"
    for bad in ({}, {"json_schema": {}, "model": "a:B"}, {"model": "no_colon"}, {"json_schema": {}, "name": "has space"},
                {"json_schema": {}, "max_retries": 11}, {"json_schema": {}, "mode": "magic"}, {"json_schema": {}, "extra": 1}):
        with pytest.raises(ValidationError):
            OutputConfig.model_validate(bad)


def test_an_agent_has_no_output_unless_asked_and_reads_one_from_a_file_shape():
    assert AgentConfig(model="a/b").output is None
    config = AgentConfig.model_validate({"model": "a/b", "output": {"json_schema": {"type": "object"}, "mode": "native"}})
    assert config.output.mode == "native"


def test_a_model_request_carries_tool_choice_and_response_format_only_when_set():
    request = ModelRequest(model="a/b", messages=())
    assert request.tool_choice is None and request.response_format is None
    assert "tool_choice" not in request.model_dump(exclude_defaults=True)
    asked = ModelRequest(model="a/b", messages=(), tool_choice="final_result", response_format={"name": "x", "schema": {}})
    assert asked.tool_choice == "final_result" and asked.response_format["name"] == "x"


def test_a_run_result_carries_its_output_and_gives_it_back_typed():
    class Invoice(BaseModel):
        number: str
        total: float

    result = RunResult(run_id="r", stop="completed", text="", usage=Usage(), steps=1, messages=(), events=(),
                       output={"number": "A-1", "total": 12.5})
    assert result.output_as(Invoice) == Invoice(number="A-1", total=12.5) and result.output_as(dict)["total"] == 12.5
    failed = RunResult(run_id="r", stop="invalid_output", text="", usage=Usage(), steps=3, messages=(), events=())
    with pytest.raises(ValueError, match="invalid_output"):
        failed.output_as(Invoice)


def test_old_run_results_still_read_and_have_no_output():
    old = {"run_id": "r", "stop": "completed", "text": "hi", "usage": {}, "steps": 1, "messages": [], "events": []}
    assert RunResult.model_validate(old).output is None


def test_the_two_events_are_in_the_event_union_and_run_finished_is_unchanged():
    adapter = TypeAdapter(Event)
    rejected = adapter.validate_python({"type": "output_rejected", "step": 2, "attempt": 1, "source": "tool",
                                        "errors": ["total: expected a number"]})
    accepted = adapter.validate_python({"type": "output_accepted", "step": 3, "source": "tool", "rejected": 1})
    assert isinstance(rejected, OutputRejected) and isinstance(accepted, OutputAccepted)
    assert "invalid_output" not in json.dumps(RunFinished.model_json_schema()), "RunFinished keeps its pinned stops"


def test_the_new_types_are_exported_and_the_run_result_lists_the_new_stop():
    schemas = export_schemas()
    for name in ("OutputConfig", "OutputRejected", "OutputAccepted"):
        assert name in schemas
    assert "invalid_output" in json.dumps(schemas["RunResult"]["properties"]["stop"])
    assert "output" in schemas["RunResult"]["properties"] and "tool_choice" in schemas["ModelRequest"]["properties"]
    assert schemas["AgentConfig"]["required"] == ["model"]
