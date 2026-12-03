"""Structured output, the pure parts: the JSON Schema checker (also against pydantic on the schemas pydantic writes), the output
spec from a model, a schema or a configuration, the output tool, JSON out of text, and the words that ask for a fix."""
import json
from typing import Literal, Optional

import pytest
from pydantic import BaseModel, Field

from aisdk.contract import OutputConfig
from aisdk.contract.errors import ConfigError
from aisdk.core.output import OutputSpec, check_schema, extract_json, validate


class Line(BaseModel):
    sku: str = Field(min_length=3)
    quantity: int = Field(ge=1)
    price: float = Field(gt=0)


class Invoice(BaseModel):
    number: str
    currency: Literal["USD", "EUR", "VND"]
    lines: list[Line] = Field(min_length=1)
    note: Optional[str] = None


INVOICE = Invoice.model_json_schema()
GOOD = {"number": "A-1", "currency": "VND", "lines": [{"sku": "abc", "quantity": 2, "price": 10.5}], "note": None}
BAD = [
    ({**GOOD, "currency": "GBP"}, "$.currency: must be one of"),
    ({**GOOD, "lines": []}, "$.lines: must have at least 1 items"),
    ({**GOOD, "lines": [{"sku": "ab", "quantity": 2, "price": 1}]}, "$.lines[0].sku: must have at least 3 characters"),
    ({**GOOD, "lines": [{"sku": "abc", "quantity": 0, "price": 1}]}, "$.lines[0].quantity: must be at least 1"),
    ({**GOOD, "lines": [{"sku": "abc", "quantity": 1, "price": 0}]}, "$.lines[0].price: must be more than 0"),
    ({**GOOD, "lines": [{"sku": "abc", "quantity": "two", "price": 1}]}, "$.lines[0].quantity: expected integer, got string"),
    ({k: v for k, v in GOOD.items() if k != "number"}, "$.number: is required"),
    ({**GOOD, "note": 5}, "$.note: fits none of the 2 allowed shapes"),
    ("not an object", "$: expected object, got string"),
]


def test_a_good_value_fits_the_schema_pydantic_wrote():
    assert validate(GOOD, INVOICE) == [] and validate({**GOOD, "note": "paid"}, INVOICE) == []


@pytest.mark.parametrize("value,error", BAD)
def test_each_wrong_value_is_named_with_its_path(value, error):
    errors = validate(value, INVOICE)
    assert any(e.startswith(error) for e in errors), errors


@pytest.mark.parametrize("value,error", BAD)
def test_the_checker_agrees_with_pydantic_on_what_is_wrong(value, error):
    assert bool(validate(value, INVOICE)) is not bool(OutputSpec.from_model(Invoice).check(value)[1] == [])


def test_hand_written_schemas_with_the_other_keywords():
    schema = {"type": "object", "additionalProperties": False, "required": ["tags", "kind"],
              "properties": {"tags": {"type": "array", "items": {"type": "string", "pattern": "^[a-z]+$"}, "uniqueItems": True,
                                      "maxItems": 3},
                             "kind": {"const": "order"}, "score": {"type": ["number", "null"], "maximum": 1, "exclusiveMinimum": 0},
                             "id": {"oneOf": [{"type": "integer"}, {"type": "string", "maxLength": 4}]},
                             "meta": {"type": "object", "additionalProperties": {"type": "integer"}},
                             "when": {"type": "string", "format": "date-time"}, "maybe": {"type": "string", "nullable": True}}}
    check_schema(schema)
    assert validate({"tags": ["a", "b"], "kind": "order", "score": None, "id": 7, "meta": {"x": 1}, "when": "whenever",
                     "maybe": None}, schema) == []
    errors = validate({"tags": ["a", "a", "B", "c"], "kind": "invoice", "score": 0, "id": 1.5, "meta": {"x": "1"}, "extra": 1}, schema)
    for needle in ("$.tags: must have at most 3 items", "$.tags: items must all be different", "$.tags[2]: must match the pattern",
                   "$.kind: must be \"order\"", "$.score: must be more than 0", "$.id: fits none", "$.meta.x: expected integer",
                   "$.extra: is not an allowed field"):
        assert any(e.startswith(needle) for e in errors), (needle, errors)


def test_integers_and_booleans_are_kept_apart_and_whole_floats_count_as_integers():
    assert validate(True, {"type": "integer"}) and validate(True, {"type": "number"}) and validate(1, {"type": "boolean"})
    assert validate(2.0, {"type": "integer"}) == [] and validate(2.5, {"type": "integer"})
    assert validate(None, {"type": "null"}) == [] and validate([], {}) == [] and validate(1, False)


def test_one_of_fails_when_more_than_one_shape_fits():
    assert validate(5, {"oneOf": [{"type": "integer"}, {"type": "number"}]})[0].startswith("$: fits 2 of the shapes")


def test_unknown_keywords_bad_patterns_and_remote_references_are_refused_when_the_spec_is_made():
    with pytest.raises(ConfigError, match="if, then"):
        OutputSpec.from_schema({"type": "object", "if": {}, "then": {}})
    with pytest.raises(ConfigError, match=r"schema.properties.x"):
        check_schema({"type": "object", "properties": {"x": {"type": "string", "contentEncoding": "base64"}}})
    with pytest.raises(ConfigError, match="pattern"):
        check_schema({"type": "string", "pattern": "("})
    with pytest.raises(ConfigError, match="local references"):
        validate(1, {"$ref": "https://example.com/s.json"})


def test_errors_are_capped():
    many = {"type": "object", "required": [f"f{i}" for i in range(40)]}
    assert len(validate({}, many)) == 20


# ---------------------------------------------------------------- the spec


def test_a_pydantic_spec_gives_back_the_json_form_and_pydantic_s_errors():
    spec = OutputSpec.from_model(Invoice)
    value, errors = spec.check({**GOOD, "lines": [{"sku": "abc", "quantity": "2", "price": "10.5"}]})
    assert errors == [] and value["lines"][0] == {"sku": "abc", "quantity": 2, "price": 10.5}, "pydantic's coercion is kept"
    _, errors = spec.check({**GOOD, "currency": "GBP"})
    assert errors and errors[0].startswith("$.currency:")


def test_a_spec_from_the_configuration_uses_its_options():
    config = OutputConfig(json_schema={"type": "object", "properties": {"a": {"type": "integer"}}}, name="answer", mode="prompted",
                          max_retries=4)
    spec = OutputSpec.from_config(config)
    assert (spec.name, spec.mode, spec.max_retries) == ("answer", "prompted", 4) and spec.check({"a": "x"})[1]
    from_file = OutputSpec.from_config(OutputConfig(schema_file="s.json"), schema={"type": "string"})
    assert from_file.check("x") == ("x", [])
    assert OutputSpec.from_config(OutputConfig(model="m:Invoice"), model=Invoice).check(GOOD)[1] == []
    with pytest.raises(ConfigError):
        OutputSpec.from_config(OutputConfig(schema_file="s.json"))


def test_of_takes_a_spec_a_schema_a_model_or_a_type():
    spec = OutputSpec.from_model(Invoice)
    assert OutputSpec.of(spec) is spec
    assert OutputSpec.of({"type": "integer"}).check(3) == (3, [])
    assert OutputSpec.of(Invoice).schema == INVOICE and OutputSpec.of(list[int]).check([1, "2"]) == ([1, 2], [])


def test_the_output_tool_carries_the_schema_and_wraps_shapes_that_are_not_objects():
    tool = OutputSpec.from_model(Invoice).tool()
    assert tool.name == "final_result" and tool.input_schema == INVOICE and "Call it once" in tool.description
    numbers = OutputSpec.of(list[int])
    wrapped = numbers.tool().input_schema
    assert wrapped["required"] == ["result"] and wrapped["properties"]["result"]["type"] == "array"
    assert numbers.from_tool({"result": [1, 2]}) == [1, 2] and OutputSpec.from_model(Invoice).from_tool(GOOD) == GOOD
    nested = OutputSpec.of(list[Line]).tool().input_schema
    assert "$defs" in nested, "references still resolve once wrapped"
    assert OutputSpec.from_model(Invoice).response_format() == {"name": "final_result", "schema": INVOICE}


def test_the_words_for_the_model_name_the_tool_and_the_errors():
    spec = OutputSpec.from_model(Invoice)
    assert "JSON Schema" in spec.instructions() and json.dumps(INVOICE, separators=(",", ":")) in spec.instructions()
    assert "final_result" in spec.tool_hint() and "final_result" in spec.call_the_tool()
    assert "- $.currency: bad" in spec.tool_errors(["$.currency: bad"]) and "Call final_result again" in spec.tool_errors(["x"])
    assert "only the corrected JSON" in spec.text_errors(["$.x: bad"])


# ---------------------------------------------------------------- JSON out of text


@pytest.mark.parametrize("text,value", [
    ('{"a": 1}', {"a": 1}),
    ('  [1, 2]  ', [1, 2]),
    ('Here it is:\n```json\n{"a": 2}\n```\nDone.', {"a": 2}),
    ('```\n{"a": 3}\n```', {"a": 3}),
    ('First draft ```json\n{"a": 0}\n``` and final:\n```json\n{"a": 4}\n```', {"a": 4}),
    ('The answer is {"a": 5, "b": {"c": 6}} as asked.', {"a": 5, "b": {"c": 6}}),
    ('"just a string"', "just a string"),
])
def test_json_is_found_in_the_text(text, value):
    assert extract_json(text) == (value, None)


@pytest.mark.parametrize("text,why", [("", "empty"), ("no json here", "no JSON"), ('{"a": 1,,}', "no JSON could be read")])
def test_text_without_json_says_why(text, why):
    value, error = extract_json(text)
    assert value is None and why in error
