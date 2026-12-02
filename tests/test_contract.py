"""The contract: immutable types, no unknown fields, stable JSON Schema."""
import json

import pytest
from pydantic import TypeAdapter, ValidationError

from aisdk.contract import (
    AgentConfig, Budget, Event, Message, ModelRequest, ModelResponse, Part, Price, TextPart, ToolCallPart,
    ToolResultPart, Usage, errors, export_schemas, split_model,
)


def test_a_contract_type_cannot_be_changed():
    part = TextPart(text="hello")
    with pytest.raises(ValidationError):
        part.text = "changed"
    message = Message.user("hi")
    with pytest.raises(ValidationError):
        message.role = "assistant"


def test_a_contract_type_rejects_an_unknown_field():
    with pytest.raises(ValidationError):
        TextPart(text="hello", bogus=1)
    with pytest.raises(ValidationError):
        AgentConfig(model="fake/x", temprature=0.2)
    with pytest.raises(ValidationError):
        Budget(max_step=3)


def test_parts_are_told_apart_by_their_type():
    data = {"role": "assistant", "content": [
        {"type": "text", "text": "looking"},
        {"type": "tool_call", "id": "c1", "name": "search", "arguments": {"q": "x"}},
    ]}
    message = Message.model_validate(data)
    assert isinstance(message.content[0], TextPart)
    assert isinstance(message.content[1], ToolCallPart)
    assert message.text == "looking"
    assert message.tool_calls[0].arguments == {"q": "x"}
    assert Message.model_validate_json(message.model_dump_json()) == message
    result = TypeAdapter(Part).validate_python({"type": "tool_result", "call_id": "c1", "content": "ok"})
    assert isinstance(result, ToolResultPart) and result.is_error is False


def test_the_schema_export_covers_the_main_types_and_does_not_change_between_calls():
    first, second = export_schemas(), export_schemas()
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert list(first) == sorted(first)
    for name in ("AgentConfig", "Message", "ModelRequest", "ModelResponse", "Usage", "RunResult", "Event", "Part"):
        assert name in first, name
    assert first["Event"]["discriminator"]["propertyName"] == "type"
    assert first["Usage"]["properties"]["cost_usd"]


def test_the_default_budget_caps_the_number_of_steps():
    assert Budget().max_steps == 25
    assert Budget().max_usd is None


def test_usage_adds_up_and_the_cost_stays_unknown_once_unknown():
    a = Usage(input_tokens=100, output_tokens=10, cache_read_tokens=60, cost_usd=0.5)
    b = Usage(input_tokens=50, output_tokens=5, cache_read_tokens=0, cost_usd=0.25)
    total = a.plus(b)
    assert (total.input_tokens, total.output_tokens, total.cache_read_tokens) == (150, 15, 60)
    assert total.cost_usd == pytest.approx(0.75)
    assert total.total_tokens == 165
    assert total.cache_hit_rate == pytest.approx(0.4)
    unknown = Usage.zero().plus(Usage(input_tokens=1))
    assert unknown.cost_usd is None
    assert unknown.plus(Usage(cost_usd=1.0)).cost_usd is None
    assert Usage().cache_hit_rate is None
    assert Usage.zero().cost_usd == 0.0


def test_usage_rejects_negative_counts():
    with pytest.raises(ValidationError):
        Usage(input_tokens=-1)
    with pytest.raises(ValidationError):
        Price(input_per_mtok=-1, output_per_mtok=1)


def test_a_model_response_reads_its_text_and_tool_calls_in_order():
    response = ModelResponse(model="fake/x", content=(
        TextPart(text="a"), ToolCallPart(id="1", name="f"), TextPart(text="b"), ToolCallPart(id="2", name="g"),
    ), stop_reason="tool_use")
    assert response.text == "ab"
    assert [c.id for c in response.tool_calls] == ["1", "2"]


def test_a_model_request_has_safe_defaults():
    request = ModelRequest(model="fake/x", messages=(Message.user("hi"),))
    assert request.stream is False and request.cache_key is None and request.tools == ()
    with pytest.raises(ValidationError):
        ModelRequest(model="fake/x", messages=(), max_tokens=0)


def test_split_model_separates_the_provider_from_the_name():
    assert split_model("anthropic/claude-x") == ("anthropic", "claude-x")
    assert split_model("openrouter/anthropic/claude-x") == ("openrouter", "anthropic/claude-x")
    assert split_model("plain") == ("", "plain")


def test_events_round_trip_through_json():
    adapter = TypeAdapter(Event)
    event = adapter.validate_python({"type": "budget_exceeded", "kind": "usd", "limit": 0.5, "used": None, "seq": 3})
    assert event.seq == 3 and event.used is None
    assert adapter.validate_json(adapter.dump_json(event)) == event
    with pytest.raises(ValidationError):
        adapter.validate_python({"type": "no_such_event"})


def test_errors_say_whether_a_retry_can_help():
    assert errors.RateLimitError("slow down", status=429, retry_after=2.0).retryable
    assert errors.RateLimitError("x").retry_after is None
    assert errors.ServerError("down", status=503).retryable
    assert errors.ModelTimeoutError("late").retryable
    assert not errors.InvalidRequestError("bad", status=400).retryable
    assert not errors.AuthError("no", status=401).retryable
    assert issubclass(errors.RateLimitError, errors.ModelError)
    assert issubclass(errors.ModelError, errors.AisdkError)
    budget = errors.BudgetError("steps", 3, 3)
    assert budget.kind == "steps" and "steps" in str(budget)
