"""Slice 2 adds types to the contract. Nothing that slice 1 wrote may stop being readable."""
import hashlib
import json

import pytest
from pydantic import TypeAdapter, ValidationError

from aisdk.contract import (
    AgentConfig, ApprovalDecided, ApprovalRequested, Event, McpServerConfig, PolicyConfig, PolicyDecided, PolicyRule,
    ToolSearchConfig, export_schemas,
)

# Short hashes of the JSON Schema of the types of slice 1 that no later slice changed (taken at the end of slice 1). Message,
# ModelRequest, ModelResponse and StreamChunk are not here: slice 5 added an optional ``extra`` to the first and third, and the
# other two embed them. ``tests/test_contract_slice5.py`` checks that growth is only additive.
SLICE1_HASHES = {
    "Budget": "dcc1a8f9e7511152", "BudgetExceeded": "780f8a06d515e36c", "CacheConfig": "65b3398369a358df",
    "ModelFallback": "5c1bc4fa2d426c2d", 
    "ModelRequested": "629b1b9d351c31e8", "ModelResponded": "5a9c15f167ae48c3", 
    "Part": "38483eca82352cd2", "Price": "2bb1c80391f66bdf", "RetryConfig": "61cb82b52a5fe63f",
    "Retrying": "72ef8c677e0a727b", "RunFinished": "d1aad65d7f1e9ab5", "RunStarted": "bcdb30af4b3a48f6",
    "TextDelta": "ebcf0b8d0d0fe746", "TextPart": "c4d46b759cada05b",
    "ToolCallDelta": "3cf3a1b128b4ab2d", "ToolCallPart": "08dbfc0cedb611a2", "ToolRequested": "153a8b71793ce269",
    "ToolResultPart": "0e9fe3a151954a32", "ToolReturned": "7a6bc6ff400e199e", "ToolSpec": "68fb26d7bb5f7693",
    "Usage": "e73317c71fd09124",
}
NEW_TYPES = [PolicyRule, PolicyConfig, McpServerConfig, ToolSearchConfig, PolicyDecided, ApprovalRequested,
             ApprovalDecided]


def _hash(schema) -> str:
    return hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()[:16]


def test_types_that_slice_1_wrote_have_the_same_schema():
    schemas = export_schemas()
    for name, expected in SLICE1_HASHES.items():
        assert _hash(schemas[name]) == expected, f"{name} changed"


def test_the_types_that_grew_only_gained_things():
    schemas = export_schemas()
    for name in ["AgentConfig", "Event", "RunResult"]:
        assert name in schemas
    old_fields = {"model", "fallback", "system", "max_tokens", "stream", "tools", "budget", "cache", "retry", "prices"}
    props = schemas["AgentConfig"]["properties"]
    assert old_fields <= set(props) and {"policy", "mcp", "tool_search"} <= set(props)
    assert schemas["AgentConfig"]["required"] == ["model"], "new fields all have defaults"
    kinds = {v["properties"]["type"]["const"] for k, v in schemas["Event"]["$defs"].items() if "type" in v.get("properties", {})}
    assert {"run_started", "tool_returned", "run_finished", "policy_decided", "approval_requested",
            "approval_decided"} <= kinds


def test_a_configuration_written_for_slice_1_still_loads_with_no_policy():
    config = AgentConfig.model_validate({"model": "echo/x", "budget": {"max_steps": 3}})
    assert config.policy == PolicyConfig() and config.mcp == () and config.tool_search.enabled is False
    assert config.policy.default == "allow" and config.policy.rules == ()


def test_new_types_are_frozen_refuse_unknown_keys_and_export_a_schema():
    schemas = export_schemas()
    for model in NEW_TYPES:
        assert model.__name__ in schemas, f"{model.__name__} is not exported"
        with pytest.raises(ValidationError):
            model.model_validate({"surprise": 1, **_minimal(model)})
    rule = PolicyRule(action="deny", tool="shell*", when={"cmd": "rm *"})
    with pytest.raises(ValidationError):
        rule.action = "allow"  # type: ignore[misc]
    assert export_schemas() == schemas


def _minimal(model):
    return {PolicyRule: {"action": "allow"}, McpServerConfig: {"name": "a", "command": ["x"]},
            PolicyDecided: {"call_id": "1", "name": "t", "action": "allow"},
            ApprovalRequested: {"call_id": "1", "name": "t"},
            ApprovalDecided: {"call_id": "1", "name": "t", "approved": True}}.get(model, {})


def test_values_are_checked():
    with pytest.raises(ValidationError):
        PolicyRule(action="maybe")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        PolicyConfig(default="ask", approval_timeout_s=0)
    with pytest.raises(ValidationError):
        McpServerConfig(name="has space", command=("x",))
    with pytest.raises(ValidationError):
        McpServerConfig(name="ok", command=())
    with pytest.raises(ValidationError):
        ToolSearchConfig(max_results=0)


def test_the_new_events_join_the_event_union_and_read_back():
    adapter = TypeAdapter(Event)
    for event in [PolicyDecided(call_id="1", name="t", action="ask", rule="r1", reason="why"),
                  ApprovalRequested(call_id="1", name="t", arguments={"a": 1}, reason="why"),
                  ApprovalDecided(call_id="1", name="t", approved=False, reason="no", by="alice")]:
        assert adapter.validate_json(event.model_dump_json()) == event
