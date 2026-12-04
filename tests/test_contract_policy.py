"""The contract of tool control: policy rules, MCP servers, tool search and the approval events. Data written before them
still reads."""

import pytest
from pydantic import TypeAdapter, ValidationError

from aisdk.contract import (
    AgentConfig, ApprovalDecided, ApprovalRequested, Event, McpServerConfig, PolicyConfig, PolicyDecided, PolicyRule,
    ToolSearchConfig, export_schemas,
)

NEW_TYPES = [PolicyRule, PolicyConfig, McpServerConfig, ToolSearchConfig, PolicyDecided, ApprovalRequested,
             ApprovalDecided]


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


def test_a_configuration_written_before_policies_still_loads_with_no_policy():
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
