"""The contract of sessions, context, memory and instructions. Data written before them still reads."""

import pytest
from pydantic import TypeAdapter, ValidationError

from aisdk.contract import (
    AgentConfig, ContextCompacted, ContextConfig, Event, InstructionsConfig, MemoryConfig, MemoryItem, MemoryRecalled,
    Message, RunResult, Session, SessionConfig, SessionLoaded, export_schemas,
)

NEW_MODELS = [SessionConfig, ContextConfig, MemoryConfig, InstructionsConfig, SessionLoaded, ContextCompacted,
              MemoryRecalled, MemoryItem, Session]


def test_the_types_that_grew_only_gained_optional_things():
    schemas = export_schemas()
    config = schemas["AgentConfig"]
    assert {"policy", "mcp", "tool_search", "session", "context", "memory", "instructions"} <= set(config["properties"])
    assert config["required"] == ["model"], "every new field has a default"
    result = schemas["RunResult"]
    assert {"session_id", "session_version"} <= set(result["properties"])
    assert set(result["required"]) == {"run_id", "stop", "text", "usage", "steps", "messages", "events"}
    kinds = {v["properties"]["type"]["const"] for v in schemas["Event"]["$defs"].values() if "type" in v.get("properties", {})}
    assert {"policy_decided", "approval_decided", "session_loaded", "context_compacted", "memory_recalled"} <= kinds


def test_a_configuration_without_sessions_still_loads_and_the_new_parts_are_off():
    config = AgentConfig.model_validate({"model": "echo/x", "policy": {"default": "ask"},
                                         "mcp": [{"name": "a", "command": ["x"]}]})
    assert config.session == SessionConfig() and config.session.dir is None
    assert config.context.strategy == "none" and config.context.max_tokens is None
    assert config.memory.dir is None and config.memory.recall == 0 and config.memory.tools is True
    assert config.instructions.rules == () and config.instructions.skills == ()


def test_a_result_written_before_sessions_still_reads_back_with_no_session():
    old = {"run_id": "r", "stop": "completed", "text": "hi", "usage": {}, "steps": 1, "messages": [], "events": []}
    result = RunResult.model_validate(old)
    assert result.session_id is None and result.session_version is None


def _minimal(model):
    return {MemoryItem: {"id": "m1", "text": "likes tea"},
            Session: {"session_id": "s", "version": 1, "messages": []},
            SessionLoaded: {"session_id": "s", "messages": 3},
            ContextCompacted: {"strategy": "window", "dropped_messages": 2, "tokens_before": 10, "tokens_after": 5},
            MemoryRecalled: {"ids": ["m1"]}}.get(model, {})


def test_new_types_are_frozen_refuse_unknown_keys_and_export_a_schema():
    schemas = export_schemas()
    for model in NEW_MODELS:
        assert model.__name__ in schemas, f"{model.__name__} is not exported"
        with pytest.raises(ValidationError):
            model.model_validate({"surprise": 1, **_minimal(model)})
    item = MemoryItem(id="m1", text="x")
    with pytest.raises(ValidationError):
        item.text = "y"  # type: ignore[misc]
    assert export_schemas() == schemas


def test_values_are_checked():
    with pytest.raises(ValidationError):
        ContextConfig(strategy="shrink")  # type: ignore[arg-type]
    for bad in ({"max_tokens": 0}, {"keep_recent": 0}, {"chunk": 0}, {"summary_max_tokens": 0}):
        with pytest.raises(ValidationError):
            ContextConfig(**bad)
    with pytest.raises(ValidationError):
        MemoryConfig(recall=21)
    with pytest.raises(ValidationError):
        MemoryConfig(default_ttl_days=0)
    with pytest.raises(ValidationError):
        MemoryItem(id="m", text="")
    with pytest.raises(ValidationError):
        Session(session_id="s", version=0, messages=())


def test_a_session_and_the_new_events_round_trip_as_json():
    session = Session(session_id="s", version=2, messages=(Message.user("hi"), Message.assistant("hello")), updated_at=5.0)
    assert Session.model_validate_json(session.model_dump_json()) == session
    adapter = TypeAdapter(Event)
    for event in [SessionLoaded(session_id="s", messages=2, repaired=1),
                  ContextCompacted(strategy="summarize", dropped_messages=4, tokens_before=900, tokens_after=300,
                                   summary_tokens=80),
                  MemoryRecalled(ids=("a", "b"))]:
        assert adapter.validate_json(event.model_dump_json()) == event
