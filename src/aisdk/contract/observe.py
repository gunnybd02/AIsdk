"""Observation records: what the gateway hands out about each model call, in a shape the receiver chooses, for a harness or a
workflow tool to keep in its own store. AIsdk only writes them out; how they are stored is the receiver's business.

A record is a set of fields, each taken from one place:

- ``call.<name>``: the call, as in the ledger (``model``, ``host``, ``cost_usd``, ``session``, ``agent``, ``answer_id``...) and a
  few values made from it (``ts_ms``, ``ms``, ``uid``, ``status_word``, ``fresh_tokens``); ``call.*`` is the whole call;
- ``usage.type`` and ``usage.tokens``: one record per kind of token above 0 (``input`` is the part neither read from nor written
  to the cache, then ``output``, ``cache_write``, ``cache_read``), for a ``usage`` record;
- ``tool.name``, ``tool.index``, ``tool.uid``: one record per tool the model asked for, for a ``tool`` record;
- ``tag.<name>``: a tag of the configuration (``tag.*`` all of them);
- ``=text``: that value itself (``=1`` is the number 1, ``=llm`` the text "llm").

A field may also be a table of fields, for a nested object. Never a prompt, an answer, a tool's arguments or a header: there is
no source for them."""
from typing import Literal, Union

from pydantic import field_validator, model_validator

from aisdk.contract.messages import Frozen

Source = Literal["call", "usage", "tool"]
FieldSpec = Union[str, dict[str, str]]
_PLACES = ("call.", "tag.", "usage.", "tool.", "=")


class ObserveRecord(Frozen):
    """One kind of record: written once per call (``call``), per kind of token (``usage``) or per tool asked for (``tool``)."""

    source: Source
    fields: dict[str, FieldSpec]

    @model_validator(mode="after")
    def _known_places(self) -> "ObserveRecord":
        for name, spec in self.fields.items():
            for value in (spec.values() if isinstance(spec, dict) else (spec,)):
                if not value.startswith(_PLACES):
                    raise ValueError(f"field {name!r}: {value!r} is not call.*, usage.*, tool.*, tag.* or =value")
                for place in ("usage", "tool"):
                    if value.startswith(place + ".") and self.source != place:
                        raise ValueError(f"field {name!r}: {value!r} is only there in a {place} record")
        return self


class ObserveOutput(Frozen):
    """Where the records go and their shape. ``preset``: ``aisdk`` (one record per call, the whole call and the tags) or
    ``aisdlc`` (rows for the AISDLC ledger: pl_usage, pl_spans, act_tool_calls). ``records``, when given, are used instead of
    the preset. ``tags`` go into every record; a value may name the gateway's environment variables, as ``${AISDLC_SID}``."""

    sink: str = ".aisdk/observe.jsonl"
    preset: Literal["aisdk", "aisdlc"] = "aisdk"
    tags: dict[str, str] = {}
    tags_from_headers: dict[str, str] = {}
    """Tag name -> request header. A call that carries the header gets its value as that tag (cut to 200 characters), in
    place of the one in ``tags``; the header is taken off before the call goes upstream. One gateway can then serve many
    runs, each naming itself, as ``{sid = "X-AISDLC-SID"}``."""
    records: tuple[ObserveRecord, ...] = ()

    @field_validator("sink")
    @classmethod
    def _a_file(cls, sink: str) -> str:
        if not sink.strip():
            raise ValueError("the sink is a file path")
        return sink
