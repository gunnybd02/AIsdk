"""Slice 11 adds to the contract and changes nothing: subagents and their limits, two events, and the system prompt's hash on a
gateway ledger line. Old data still reads."""
import json

import pytest
from pydantic import TypeAdapter, ValidationError

from aisdk.contract import (
    AgentConfig, Event, GatewayCall, MultiAgentConfig, OutputConfig, SubagentConfig, SubagentFinished, SubagentStarted, Usage,
    export_schemas,
)


def test_a_subagent_has_safe_defaults():
    child = SubagentConfig(name="researcher", description="Finds facts")
    assert (child.model, child.system, child.tools, child.max_usd, child.max_steps, child.cache) == (None, "", (), None, 10, "auto")
    assert child.output is None and child.source is None
    typed = SubagentConfig(name="extract_1", description="x", output=OutputConfig(json_schema={"type": "object"}), cache="none")
    assert typed.output.mode == "tool" and typed.cache == "none"


@pytest.mark.parametrize("bad", [{"name": "Researcher", "description": "x"}, {"name": "1st", "description": "x"},
                                 {"name": "has space", "description": "x"}, {"name": "ok", "description": ""},
                                 {"name": "ok", "description": "x", "max_usd": 0}, {"name": "ok", "description": "x", "max_steps": 0},
                                 {"name": "ok", "description": "x", "cache": "always"}, {"name": "ok", "description": "x", "extra": 1}])
def test_wrong_subagents_are_refused(bad):
    with pytest.raises(ValidationError):
        SubagentConfig.model_validate(bad)


def test_the_limits_default_to_one_level_and_four_at_once():
    limits = MultiAgentConfig()
    assert (limits.tool_name, limits.max_depth, limits.max_parallel, limits.agents_dir) == ("delegate", 1, 4, None)
    assert limits.tool_map == {} and limits.model_map == {}
    for bad in ({"max_depth": 0}, {"max_depth": 6}, {"max_parallel": 0}, {"tool_name": "a b"}):
        with pytest.raises(ValidationError):
            MultiAgentConfig.model_validate(bad)


def test_an_agent_has_no_subagents_unless_given_and_two_of_one_name_are_refused():
    config = AgentConfig(model="a/b")
    assert config.subagents == () and config.multiagent == MultiAgentConfig()
    two = {"model": "a/b", "subagents": [{"name": "r", "description": "x"}, {"name": "w", "description": "y"}]}
    assert [s.name for s in AgentConfig.model_validate(two).subagents] == ["r", "w"]
    with pytest.raises(ValidationError, match="two subagents are named r"):
        AgentConfig.model_validate({"model": "a/b", "subagents": [{"name": "r", "description": "x"}] * 2})


def test_the_two_events_are_in_the_event_union():
    adapter = TypeAdapter(Event)
    started = adapter.validate_python({"type": "subagent_started", "call_id": "c1", "name": "r", "model": "a/b", "task": "find"})
    finished = adapter.validate_python({"type": "subagent_finished", "call_id": "c1", "name": "r", "stop": "completed", "steps": 2,
                                        "usage": {"input_tokens": 100, "output_tokens": 5, "cost_usd": 0.001}})
    assert isinstance(started, SubagentStarted) and started.depth == 1
    assert isinstance(finished, SubagentFinished) and finished.usage == Usage(input_tokens=100, output_tokens=5, cost_usd=0.001)


def test_old_ledger_lines_still_read_and_new_ones_carry_the_system_hash():
    old = {"ts": 1, "wire": "anthropic", "path": "/v1/messages", "status": 200}
    assert GatewayCall.model_validate(old).system_hash is None and GatewayCall.model_validate(old).agent is None
    line = GatewayCall(**old, system_hash="abc123", agent="You are a code reviewer")
    assert GatewayCall.model_validate_json(line.model_dump_json()) == line


def test_the_new_types_are_exported():
    schemas = export_schemas()
    for name in ("SubagentConfig", "MultiAgentConfig", "SubagentStarted", "SubagentFinished"):
        assert name in schemas
    assert "subagents" in schemas["AgentConfig"]["properties"] and schemas["AgentConfig"]["required"] == ["model"]
    assert "system_hash" in json.dumps(schemas["GatewayCall"])
