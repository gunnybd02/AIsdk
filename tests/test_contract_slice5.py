"""Slice 5 gives Message and ModelResponse an optional ``extra``. Everything that embeds them grew with them, and nothing else changed."""
import hashlib
import json

import pytest
from pydantic import ValidationError

from aisdk.contract import AgentConfig, Message, ModelRequest, ModelResponse, Session, StreamChunk, TextPart, export_schemas
from test_contract_slice2 import SLICE1_HASHES
from test_contract_slice3 import SLICE2_HASHES
from test_contract_slice4 import SLICE3_HASHES

# The types that embed Message or ModelResponse: what they had before slice 5 (every field and which were required).
BEFORE = {
    "Message": ({"role", "content"}, {"role", "content"}),
    "ModelRequest": ({"model", "messages", "system", "tools", "max_tokens", "temperature", "cache_key", "cache_ttl",
                      "stream", "extra"}, {"model", "messages"}),
    "ModelResponse": ({"model", "content", "stop_reason", "usage", "raw_id"}, {"model"}),
    "StreamChunk": ({"type", "text", "index", "call_id", "name", "arguments_delta", "response"}, {"type"}),
    "Session": ({"session_id", "version", "messages", "updated_at"}, {"session_id", "version", "messages"}),
}


def _hash(schema) -> str:
    return hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()[:16]


def test_types_that_nothing_in_slice_5_touches_still_have_their_old_schema():
    schemas = export_schemas()
    for name, expected in {**SLICE1_HASHES, **SLICE2_HASHES, **SLICE3_HASHES}.items():
        assert _hash(schemas[name]) == expected, f"{name} changed"


@pytest.mark.parametrize("name", sorted(BEFORE))
def test_the_types_that_grew_kept_every_old_field_and_required_nothing_new(name):
    schema = export_schemas()[name]
    fields, required = BEFORE[name]
    assert fields <= set(schema["properties"]) and set(schema.get("required", [])) == required


def test_only_message_and_model_response_gained_a_field_and_it_is_extra():
    schemas = export_schemas()
    assert "extra" in schemas["Message"]["properties"] and "extra" in schemas["ModelResponse"]["properties"]
    assert set(schemas["Message"]["properties"]) == BEFORE["Message"][0] | {"extra"}
    assert set(schemas["ModelResponse"]["properties"]) == BEFORE["ModelResponse"][0] | {"extra"}
    assert "provider_options" in schemas["AgentConfig"]["properties"] and schemas["AgentConfig"]["required"] == ["model"]


def test_old_data_without_extra_still_reads_and_extra_defaults_to_empty():
    assert Message.model_validate({"role": "user", "content": [{"type": "text", "text": "hi"}]}).extra == {}
    assert ModelResponse.model_validate({"model": "a/b"}).extra == {}
    assert AgentConfig.model_validate({"model": "a/b"}).provider_options == {}
    old_session = {"session_id": "s", "version": 1, "messages": [{"role": "user", "content": []}]}
    assert Session.model_validate(old_session).messages[0].extra == {}


def test_extra_survives_json_unchanged_including_nested_structures_and_odd_characters():
    details = [{"type": "reasoning.text", "text": "Let's count: r(3) — ünï ✓", "format": "unknown", "index": 0},
               {"type": "reasoning.encrypted", "data": "AbC+/==", "id": None}]
    message = Message(role="assistant", content=(TextPart(text="3"),), extra={"reasoning_details": details})
    again = Message.model_validate_json(message.model_dump_json())
    assert again == message and again.extra["reasoning_details"] == details
    assert json.dumps(again.extra, sort_keys=True) == json.dumps({"reasoning_details": details}, sort_keys=True)


def test_extra_does_not_make_two_equal_looking_messages_equal_and_the_field_rejects_non_objects():
    assert Message.user("x") != Message(role="user", content=Message.user("x").content, extra={"k": 1})
    with pytest.raises(ValidationError):
        Message(role="user", content=(), extra=["not", "an", "object"])


def test_embedding_types_still_build_from_old_style_calls():
    request = ModelRequest(model="a/b", messages=(Message.user("hi"),))
    chunk = StreamChunk(type="done", response=ModelResponse(model="a/b"))
    assert request.messages[0].extra == {} and chunk.response.extra == {}
