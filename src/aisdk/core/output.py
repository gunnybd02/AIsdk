"""Structured output, the pure parts: check a value against a schema, the output tool, JSON out of a text, and the words that
ask the model to fix a wrong answer. The loop decides when to use them.

Two ways to check. A pydantic model (``OutputSpec.from_model``) is checked by pydantic itself, and the output is its JSON form.
A JSON Schema (``OutputSpec.from_schema``) is checked here, without a dependency, on a subset of JSON Schema that covers what
pydantic writes and what people write by hand: ``type`` (one or a list), ``properties``, ``required``, ``additionalProperties``,
``items``, ``enum``, ``const``, ``minimum``/``maximum`` (and the exclusive ones), ``minLength``/``maxLength``, ``pattern``,
``minItems``/``maxItems``, ``uniqueItems``, ``anyOf``/``oneOf``/``allOf``, ``$ref`` into ``$defs``/``definitions``, and
``nullable``. ``format`` is accepted and not checked. Any other keyword is refused when the spec is made, so a schema never
seems to be checked when it is not.
"""
import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

from pydantic import TypeAdapter, ValidationError

from aisdk.contract.errors import ConfigError
from aisdk.contract.model import ToolSpec
from aisdk.contract.output import DEFAULT_OUTPUT_DESCRIPTION, DEFAULT_OUTPUT_TOOL, OutputConfig, OutputMode

ANNOTATIONS = {"title", "description", "default", "examples", "$schema", "$id", "$comment", "readOnly", "writeOnly", "deprecated",
               "format", "discriminator"}
CHECKED = {"type", "properties", "required", "additionalProperties", "items", "enum", "const", "minimum", "maximum",
           "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength", "pattern", "minItems", "maxItems", "uniqueItems",
           "anyOf", "oneOf", "allOf", "$ref", "$defs", "definitions", "nullable"}
MAX_ERRORS = 20
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}


# ---------------------------------------------------------------- checking a JSON Schema


def check_schema(schema: Any, where: str = "schema") -> None:
    """Refuse a schema that uses a keyword this checker does not know, naming where it is."""
    if isinstance(schema, bool):
        return
    if not isinstance(schema, dict):
        raise ConfigError(f"{where}: a schema is an object")
    unknown = sorted(set(schema) - CHECKED - ANNOTATIONS)
    if unknown:
        raise ConfigError(f"{where}: the keyword(s) {', '.join(unknown)} cannot be checked; supported: {', '.join(sorted(CHECKED))}")
    for key in ("properties", "$defs", "definitions"):
        for name, inner in (schema.get(key) or {}).items():
            check_schema(inner, f"{where}.{key}.{name}")
    for key in ("anyOf", "oneOf", "allOf"):
        for index, inner in enumerate(schema.get(key) or []):
            check_schema(inner, f"{where}.{key}[{index}]")
    for key in ("items", "additionalProperties"):
        if key in schema and not isinstance(schema[key], bool):
            check_schema(schema[key], f"{where}.{key}")
    if "pattern" in schema:
        try:
            re.compile(schema["pattern"])
        except re.error as e:
            raise ConfigError(f"{where}.pattern: not a valid pattern ({e})") from None


def _type_ok(value: Any, kind: str) -> bool:
    if kind == "null":
        return value is None
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool) or isinstance(value, float) and value.is_integer()
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    expected = _TYPES.get(kind)
    return expected is not None and isinstance(value, expected) and not (kind != "boolean" and isinstance(value, bool))


def _name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    return {float: "number", str: "string", list: "array", dict: "object"}.get(type(value), type(value).__name__)


def _resolve(ref: str, root: dict) -> dict:
    if not ref.startswith("#/"):
        raise ConfigError(f"only local references are supported, not {ref!r}")
    target: Any = root
    for part in ref[2:].split("/"):
        target = target.get(part.replace("~1", "/").replace("~0", "~")) if isinstance(target, dict) else None
    if not isinstance(target, (dict, bool)):
        raise ConfigError(f"the reference {ref!r} points at nothing")
    return target  # type: ignore[return-value]


def _check(value: Any, schema: Any, root: dict, path: str, errors: list[str]) -> None:
    if len(errors) >= MAX_ERRORS:
        return
    if schema is True or schema == {}:
        return
    if schema is False:
        errors.append(f"{path}: no value is allowed here")
        return
    if "$ref" in schema:
        _check(value, _resolve(schema["$ref"], root), root, path, errors)
        rest = {k: v for k, v in schema.items() if k != "$ref"}
        if set(rest) - ANNOTATIONS:
            _check(value, rest, root, path, errors)
        return
    if schema.get("nullable") and value is None:
        return
    for inner in schema.get("allOf") or []:
        _check(value, inner, root, path, errors)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            outcomes = []
            for inner in schema[key]:
                found: list[str] = []
                _check(value, inner, root, path, found)
                outcomes.append(found)
            fits = sum(1 for found in outcomes if not found)
            if fits == 0:
                closest = min(outcomes, key=len)
                errors.append(f"{path}: fits none of the {len(outcomes)} allowed shapes; the closest is off by: " + "; ".join(closest[:3]))
                return
            if key == "oneOf" and fits > 1:
                errors.append(f"{path}: fits {fits} of the shapes where exactly one is allowed")
                return
    kinds = schema.get("type")
    if kinds is not None:
        kinds = [kinds] if isinstance(kinds, str) else list(kinds)
        if not any(_type_ok(value, k) for k in kinds):
            errors.append(f"{path}: expected {' or '.join(kinds)}, got {_name(value)}")
            return
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: must be one of {json.dumps(schema['enum'], ensure_ascii=False)}, got {json.dumps(value, ensure_ascii=False)}")
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: must be {json.dumps(schema['const'], ensure_ascii=False)}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        for key, test, words in (("minimum", lambda v, m: v >= m, "at least"), ("maximum", lambda v, m: v <= m, "at most"),
                                 ("exclusiveMinimum", lambda v, m: v > m, "more than"),
                                 ("exclusiveMaximum", lambda v, m: v < m, "less than")):
            if key in schema and isinstance(schema[key], (int, float)) and not test(value, schema[key]):
                errors.append(f"{path}: must be {words} {schema[key]}, got {value}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: must have at least {schema['minLength']} characters")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: must have at most {schema['maxLength']} characters")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: must match the pattern {schema['pattern']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: must have at least {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: must have at most {schema['maxItems']} items")
        if schema.get("uniqueItems") and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
            errors.append(f"{path}: items must all be different")
        if "items" in schema:
            for index, item in enumerate(value):
                _check(item, schema["items"], root, f"{path}[{index}]", errors)
    if isinstance(value, dict):
        properties = schema.get("properties") or {}
        for name in schema.get("required") or []:
            if name not in value:
                errors.append(f"{path}.{name}: is required")
        for name, item in value.items():
            if name in properties:
                _check(item, properties[name], root, f"{path}.{name}", errors)
            elif "additionalProperties" in schema:
                extra = schema["additionalProperties"]
                if extra is False:
                    errors.append(f"{path}.{name}: is not an allowed field")
                elif isinstance(extra, dict):
                    _check(item, extra, root, f"{path}.{name}", errors)


def validate(value: Any, schema: dict) -> list[str]:
    """What is wrong with ``value`` for ``schema``, each with its path (``$.items[2].price: ...``); empty when it fits."""
    errors: list[str] = []
    _check(value, schema, schema, "$", errors)
    return [e[:300] for e in errors[:MAX_ERRORS]]


# ---------------------------------------------------------------- the output spec


@dataclass(frozen=True)
class OutputSpec:
    """The shape of the final answer and how to ask for it, ready for the loop. ``check`` returns the value to keep (pydantic's
    JSON form for a model) and the errors (empty when it fits)."""

    schema: dict
    check: Callable[[Any], tuple[Any, list[str]]]
    name: str = DEFAULT_OUTPUT_TOOL
    description: str = DEFAULT_OUTPUT_DESCRIPTION
    mode: OutputMode = "tool"
    max_retries: int = 2

    @classmethod
    def from_schema(cls, schema: dict, **options: Any) -> "OutputSpec":
        check_schema(schema)
        return cls(schema=schema, check=lambda value: (value, validate(value, schema)), **options)

    @classmethod
    def from_model(cls, model: Any, **options: Any) -> "OutputSpec":
        adapter = TypeAdapter(model)

        def check(value: Any) -> tuple[Any, list[str]]:
            try:
                parsed = adapter.validate_python(value)
            except ValidationError as e:
                return value, [f"$.{'.'.join(str(p) for p in item['loc'])}: {item['msg']}".replace("$.:", "$:")
                               for item in e.errors()[:MAX_ERRORS]]
            return adapter.dump_python(parsed, mode="json"), []

        return cls(schema=adapter.json_schema(), check=check, **options)

    @classmethod
    def from_config(cls, config: OutputConfig, *, schema: Optional[dict] = None, model: Any = None) -> "OutputSpec":
        """From the configuration, once its schema file was read (``schema``) or its ``module:Class`` imported (``model``)."""
        options = dict(name=config.name, description=config.description, mode=config.mode, max_retries=config.max_retries)
        if model is not None:
            return cls.from_model(model, **options)
        found = config.json_schema if config.json_schema is not None else schema
        if found is None:
            raise ConfigError("output: the schema was not given")
        return cls.from_schema(found, **options)

    @classmethod
    def of(cls, shape: Any) -> "OutputSpec":
        """From what a caller passes as ``output=``: a spec, a JSON Schema dict, or a type pydantic reads."""
        if isinstance(shape, OutputSpec):
            return shape
        if isinstance(shape, OutputConfig):
            return cls.from_config(shape)
        if isinstance(shape, dict):
            return cls.from_schema(shape)
        return cls.from_model(shape)

    # ---------------------------------------------------- the tool

    @property
    def wrapped(self) -> bool:
        """A tool's input is an object; any other shape is put under ``result``."""
        return self.schema.get("type") != "object"

    def tool(self) -> ToolSpec:
        if self.wrapped:
            schema = {"type": "object", "properties": {"result": self.schema}, "required": ["result"]}
            for key in ("$defs", "definitions"):
                if key in self.schema:
                    schema[key] = self.schema[key]
        else:
            schema = self.schema
        return ToolSpec(name=self.name, description=self.description, input_schema=schema)

    def from_tool(self, arguments: Any) -> Any:
        if self.wrapped and isinstance(arguments, dict) and set(arguments) == {"result"}:
            return arguments["result"]
        return arguments

    def response_format(self) -> dict:
        return {"name": self.name, "schema": self.schema}

    # ---------------------------------------------------- words for the model

    def instructions(self) -> str:
        """For the text modes: what the final answer must look like."""
        return ("When you give your final answer, reply with only a JSON value that fits this JSON Schema, and no other text:\n"
                + json.dumps(self.schema, ensure_ascii=False, separators=(",", ":")))

    def tool_hint(self) -> str:
        return f"When you have the final answer, give it by calling the {self.name} tool, once."

    def tool_errors(self, errors: list[str]) -> str:
        return (f"This does not fit the required shape:\n" + "\n".join(f"- {e}" for e in errors)
                + f"\nCall {self.name} again with every field fixed.")

    def text_errors(self, errors: list[str]) -> str:
        return ("Your final answer does not fit the required JSON Schema:\n" + "\n".join(f"- {e}" for e in errors)
                + "\nReply again with only the corrected JSON.")

    def call_the_tool(self) -> str:
        return f"Give your final answer now by calling the {self.name} tool. Do not answer in text."


# ---------------------------------------------------------------- JSON out of a text

_FENCE = re.compile(r"```(?:json|JSON)?\s*\n(.*?)```", re.S)


def extract_json(text: str) -> tuple[Any, Optional[str]]:
    """The JSON value in an answer: the whole text, else the last fenced block, else the widest ``{...}`` or ``[...]``.
    Returns (value, None), or (None, why) when there is none."""
    stripped = text.strip()
    if not stripped:
        return None, "the answer is empty; it must be a JSON value"
    candidates = [stripped, *reversed(_FENCE.findall(text))]
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = text.find(opener), text.rfind(closer)
        if 0 <= start < end:
            candidates.append(text[start:end + 1])
    last_error = None
    for candidate in candidates:
        try:
            return json.loads(candidate), None
        except json.JSONDecodeError as e:
            last_error = e
    return None, f"no JSON could be read from the answer ({last_error.msg} at line {last_error.lineno})" if last_error else \
        "no JSON in the answer"
