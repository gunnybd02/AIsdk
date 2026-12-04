"""Observation records, pure: what an answer says about itself beyond its usage (its id and the tools the model asked for),
and the records a call gives under the shapes of ``ObserveOutput`` (see ``aisdk.contract.observe``). Writing them is the
gateway's."""
import hashlib
import json
from typing import Mapping, Optional

from aisdk.contract.gateway import GatewayCall
from aisdk.contract.observe import FieldSpec, ObserveOutput, ObserveRecord

# ---------------------------------------------------------------- what an answer says


def _tools_of_items(items: object, kind: str) -> list[tuple[str, str]]:
    """(call id, tool name) of the tool items of an answer: Anthropic ``tool_use`` blocks or Responses ``*_call`` items."""
    found = []
    for i, item in enumerate(items if isinstance(items, list) else []):
        if not isinstance(item, Mapping):
            continue
        typed = str(item.get("type") or "")
        if kind == "anthropic" and typed == "tool_use":
            found.append((str(item.get("id") or i), str(item.get("name") or "?")))
        elif kind == "responses" and typed.endswith("_call"):
            found.append((str(item.get("call_id") or item.get("id") or i), str(item.get("name") or typed[:-5])))
    return found


def _chat_tools(choices: object, key: str) -> list[tuple[str, str]]:
    found = []
    for choice in choices if isinstance(choices, list) else []:
        part = choice.get(key) if isinstance(choice, Mapping) else None
        for call in (part.get("tool_calls") or []) if isinstance(part, Mapping) else []:
            function = call.get("function") if isinstance(call, Mapping) else None
            if isinstance(function, Mapping) and function.get("name"):  # a stream names a tool in its first piece only
                found.append((str(call.get("id") or call.get("index")), str(function["name"])))
    return found


def marks(wire: str, data: Mapping[str, object]) -> tuple[Optional[str], list[tuple[str, str]]]:
    """The answer's id and its tools as (call id, name), from a whole answer or one event of a stream, for each wire."""
    if wire == "anthropic":
        kind = data.get("type")
        message = data.get("message") if kind == "message_start" else data
        ident = message.get("id") if isinstance(message, Mapping) and kind in ("message_start", "message") else None
        if kind == "content_block_start":
            return None, _tools_of_items([data.get("content_block")], "anthropic")
        return (str(ident) if ident else None), _tools_of_items(data.get("content") if kind == "message" else None, "anthropic")
    if wire == "openai":
        ident = data.get("id")
        found = _chat_tools(data.get("choices"), "delta") + _chat_tools(data.get("choices"), "message")
        return (str(ident) if ident else None), found
    inner = data.get("response") if isinstance(data.get("response"), Mapping) else data
    ident = inner.get("id") if isinstance(inner, Mapping) and str(inner.get("id") or "").startswith(("resp", "gen")) else None
    items = [data["item"]] if isinstance(data.get("item"), Mapping) else inner.get("output") if isinstance(inner, Mapping) else None
    return (str(ident) if ident else None), _tools_of_items(items, "responses")


# ---------------------------------------------------------------- the records of a call

_AISDLC = (
    ObserveRecord(source="usage", fields={
        "table": "=pl_usage", "sid": "tag.sid", "message_id": "call.answer_id", "token_type": "usage.type",
        "tokens": "usage.tokens", "model": "call.model", "file": "=aisdk-gateway", "turn": "tag.turn", "at": "call.ts_ms"}),
    ObserveRecord(source="call", fields={
        "table": "=pl_spans", "uid": "call.uid", "sid": "tag.sid", "turn": "tag.turn", "parent": "tag.parent", "kind": "=llm",
        "status": "call.status_word", "name": "call.model", "ms": "call.ms", "done": "=1", "at": "call.ts_ms",
        "attrs": {"model": "call.model", "message": "call.answer_id", "host": "call.host", "cost_usd": "call.cost_usd",
                  "harness_session": "call.session", "agent": "call.agent", "stream_end": "call.stream_end", "plan": "tag.plan"}}),
    ObserveRecord(source="tool", fields={
        "table": "=act_tool_calls", "sid": "tag.sid", "agent": "call.agent", "tool": "tool.name", "service": "tag.service",
        "plan_id": "tag.plan", "uid": "tool.uid", "at": "call.ts_ms"}),
)
_AISDK = (ObserveRecord(source="call", fields={"type": "=model_call", "call": "call.*", "tags": "tag.*"}),)
PRESETS = {"aisdk": _AISDK, "aisdlc": _AISDLC}


DERIVED = ("ts_ms", "ms", "fresh_tokens", "uid", "status_word")  # made from the call; call.* is the call as in the ledger


def _hex(*parts: object) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:32]


def _call_values(call: GatewayCall) -> dict[str, object]:
    values: dict[str, object] = call.model_dump(mode="json")
    fresh = max(0, call.input_tokens - call.cache_read_tokens - call.cache_write_tokens)
    values.update(ts_ms=int(call.ts * 1000), ms=int(call.seconds * 1000), fresh_tokens=fresh,
                  uid=_hex(call.ts, call.answer_id, call.session, call.path, call.status),
                  status_word="ok" if call.status < 400 and call.refused is None else "error")
    return values


def _usage_rows(call: GatewayCall) -> list[dict[str, object]]:
    fresh = max(0, call.input_tokens - call.cache_read_tokens - call.cache_write_tokens)
    kinds = (("input", fresh), ("output", call.output_tokens), ("cache_write", call.cache_write_tokens),
             ("cache_read", call.cache_read_tokens))
    return [{"type": kind, "tokens": tokens} for kind, tokens in kinds if tokens > 0]


def _value(spec: str, place: Mapping[str, Mapping[str, object]]) -> object:
    if spec.startswith("="):
        try:
            return json.loads(spec[1:])
        except json.JSONDecodeError:
            return spec[1:]
    where, _, name = spec.partition(".")
    values = place.get(where, {})
    if name == "*":
        return {k: v for k, v in values.items() if not (where == "call" and k in DERIVED)}
    return values.get(name)


def _fill(fields: Mapping[str, FieldSpec], place: Mapping[str, Mapping[str, object]]) -> dict[str, object]:
    return {name: ({k: _value(v, place) for k, v in spec.items()} if isinstance(spec, dict) else _value(spec, place))
            for name, spec in fields.items()}


def records(call: GatewayCall, output: ObserveOutput, tags: Mapping[str, str]) -> list[dict[str, object]]:
    """The records of one call under ``output``'s shapes (its ``records``, else its preset), in order: each shape, then each
    of its rows (one for a call, one per kind of token above 0, one per tool asked for)."""
    place: dict[str, Mapping[str, object]] = {"call": _call_values(call), "tag": dict(tags)}
    uid = place["call"]["uid"]
    out = []
    for shape in output.records or PRESETS[output.preset]:
        if shape.source == "call":
            rows: list[dict[str, object]] = [{}]
        elif shape.source == "usage":
            rows = _usage_rows(call)
        else:
            rows = [{"name": name, "index": i, "uid": _hex(uid, i, name)} for i, name in enumerate(call.tool_calls)]
        out += [_fill(shape.fields, place if shape.source == "call" else {**place, shape.source: row}) for row in rows]
    return out
