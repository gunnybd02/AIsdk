"""Tool search: with many tools, show the model a few and let it ask for the rest.

At first the model sees the ``pinned`` tools and one more, ``tool_search``. It calls ``tool_search`` with a few words;
the answer lists the tools that match, and from the next model call on those tools are shown with their full schemas.

The set of shown tools is worked out from the conversation: a tool is shown once an earlier ``tool_search`` result in the
messages named it. Nothing is kept between calls, so a run resumed from its messages shows the same tools. Tools are
only ever added, and in the order they were found, so what was sent before stays a prefix of what is sent next.

Cost to know: most providers cache by prefix and tools come first, so the call that adds tools does not hit the cache for
the system prompt and the messages. This pays off when the tools are many and a run uses few of them.
"""
import json
import re
from typing import Any, Optional, Sequence

from aisdk.contract.errors import ConfigError, ToolError
from aisdk.contract.messages import Message, ToolCallPart, ToolResultPart
from aisdk.contract.model import ToolSpec
from aisdk.ports.tools import Tool

SEARCH_TOOL_NAME = "tool_search"
_SEARCH_SPEC = ToolSpec(
    name=SEARCH_TOOL_NAME,
    description=("Find tools that are not shown yet. Give a few words about what you need; the tools that match are "
                 "made available on your next turn."),
    input_schema={"type": "object", "properties": {"query": {"type": "string", "description": "words about the task"}},
                  "required": ["query"], "additionalProperties": False},
)
_WORD = re.compile(r"[a-z0-9]+")
_NAME_SPLIT = re.compile(r"[_\-.\s]+")


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


class _SearchTool:
    """The ``tool_search`` tool: it only answers; what it finds is shown by ``ToolSearch.visible``."""

    spec = _SEARCH_SPEC

    def __init__(self, owner: "ToolSearch") -> None:
        self._owner = owner

    async def call(self, arguments: dict[str, Any]) -> str:
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ToolError("tool_search needs a query: a few words about what you need")
        return self._owner.search(query)


class ToolSearch:
    """Hides ``tools`` (except the pinned ones) until the model searches for them.

    Give the agent ``search.tool`` along with the tools, and ``search`` as its tool selector (``Agent`` does both when
    it is given a ``ToolSearchConfig``).
    """

    def __init__(self, tools: Sequence[Tool], *, pinned: Sequence[str] = (), max_results: int = 5) -> None:
        by_name = {tool.spec.name: tool for tool in tools}
        if SEARCH_TOOL_NAME in by_name:
            raise ConfigError(f"a tool is already named {SEARCH_TOOL_NAME!r}")
        unknown = [name for name in pinned if name not in by_name]
        if unknown:
            raise ConfigError(f"tool_search.pinned names tools that do not exist: {', '.join(unknown)}")
        self._pinned = tuple(dict.fromkeys(pinned))
        self._hidden = {name: tool.spec for name, tool in by_name.items() if name not in self._pinned}
        self._max = max_results
        self._by_name = by_name
        self.tool: Tool = _SearchTool(self)

    # --- what the model is shown -----------------------------------------------------------------------------------
    def visible(self, messages: Sequence[Message]) -> tuple[ToolSpec, ...]:
        """``tool_search``, the pinned tools, then the tools found so far in the order they were found."""
        shown = [_SEARCH_SPEC, *(self._by_name[name].spec for name in self._pinned)]
        shown += [self._hidden[name] for name in self._found(messages)]
        return tuple(shown)

    def _found(self, messages: Sequence[Message]) -> list[str]:
        searches: set[str] = set()
        found: list[str] = []
        for message in messages:
            for part in message.content:
                if isinstance(part, ToolCallPart) and part.name == SEARCH_TOOL_NAME:
                    searches.add(part.id)
                elif isinstance(part, ToolResultPart) and part.call_id in searches and not part.is_error:
                    for name in self._names_in(part.content):
                        if name in self._hidden and name not in found:
                            found.append(name)
        return found

    @staticmethod
    def _names_in(content: str) -> list[str]:
        try:
            data = json.loads(content)
            return [str(item["name"]) for item in data["tools"]]
        except (ValueError, KeyError, TypeError):
            return []

    # --- the search ------------------------------------------------------------------------------------------------
    def search(self, query: str) -> str:
        """The answer to ``tool_search``: the best matches among the hidden tools, as JSON the model can read."""
        wanted = {w for w in _words(query) if len(w) >= 3}  # "a", "in", "to" would match everything
        scored: list[tuple[int, str]] = []
        for name, spec in self._hidden.items():
            name_words = set(_words(" ".join(_NAME_SPLIT.split(name))))
            description_words = set(_words(spec.description))
            score = sum(3 for w in wanted if w in name_words)
            score += sum(2 for w in wanted if w not in name_words and w in name.lower())
            score += sum(1 for w in wanted if w in description_words)
            if score:
                scored.append((-score, name))
        top = [name for _, name in sorted(scored)[: self._max]]
        if not top:
            return json.dumps({"tools": [], "note": "no tool matches; try other words",
                               "available": sorted(self._hidden)[:100]}, ensure_ascii=False)
        return json.dumps({"tools": [{"name": n, "description": self._hidden[n].description[:200]} for n in top]},
                          ensure_ascii=False)

    @property
    def hidden_count(self) -> int:
        """How many tools the model must search for."""
        return len(self._hidden)


def selector_for(tools: Sequence[Tool], pinned: Sequence[str], max_results: int) -> Optional[ToolSearch]:
    """A ``ToolSearch`` over ``tools``, or None when there is nothing to hide."""
    search = ToolSearch(tools, pinned=pinned, max_results=max_results)
    return search if search.hidden_count else None
