"""Where to mark a prompt for caching, by the rule of the provider that will get it.

The policy only adds marks (and sets or clears the cache key and lifetime). It never changes, moves or drops content,
so the start of a conversation stays byte for byte the same from one call to the next, which is what makes a cache hit.
In ``auto`` mode the policy owns the marks: any mark already on the request is replaced, so applying it twice, or again
after a fallback to another model, gives the same result.

For a provider that caches by marks the places are, most important first:
  1. the last part of the last message: the conversation so far, ready for the next turn;
  2. the last tool: all the tool definitions;
  3. the last system part: the whole system prompt;
  4. the last part of the earlier user message: where the previous call ended, so its cache is still found even after
     the conversation grew (providers look back only a limited number of blocks from a mark).
"""
from typing import Optional

from aisdk.contract.config import CacheConfig
from aisdk.contract.messages import Message, TextPart, ToolResultPart
from aisdk.contract.model import ModelRequest
from aisdk.core.cache.capabilities import CacheRules, ProviderCache


def _can_carry_a_mark(part: object) -> bool:
    """A part that can be marked: text or a tool result, and not empty (providers refuse a mark on empty text)."""
    if isinstance(part, TextPart):
        return bool(part.text)
    if isinstance(part, ToolResultPart):
        return bool(part.content)
    return False


def _last_markable(message: Message) -> Optional[int]:
    for index in range(len(message.content) - 1, -1, -1):
        if _can_carry_a_mark(message.content[index]):
            return index
    return None


def strip_breakpoints(request: ModelRequest) -> ModelRequest:
    """The same request with no cache mark anywhere."""
    def clean_part(part):
        return part.model_copy(update={"cache_breakpoint": False}) if getattr(part, "cache_breakpoint", False) else part

    messages = tuple(m.model_copy(update={"content": tuple(clean_part(p) for p in m.content)}) for m in request.messages)
    system = tuple(clean_part(p) for p in request.system)
    tools = tuple(t.model_copy(update={"cache_breakpoint": False}) if t.cache_breakpoint else t for t in request.tools)
    return request.model_copy(update={"messages": messages, "system": system, "tools": tools})


def _place_breakpoints(request: ModelRequest, maximum: int) -> ModelRequest:
    """Mark up to ``maximum`` places of a request that has no marks yet."""
    wanted: list[str] = []  # in priority order
    messages = list(request.messages)
    tail = len(messages) - 1
    tail_part = _last_markable(messages[tail]) if messages else None
    if tail_part is not None:
        wanted.append("tail")
    if request.tools:
        wanted.append("tools")
    if request.system and _can_carry_a_mark(request.system[-1]):
        wanted.append("system")
    anchor = next((i for i in range(tail - 1, -1, -1)
                   if messages[i].role == "user" and _last_markable(messages[i]) is not None), None)
    if tail_part is not None and anchor is not None:
        wanted.append("anchor")

    chosen = set(wanted[:maximum])
    update: dict = {}
    if "tools" in chosen:
        update["tools"] = request.tools[:-1] + (request.tools[-1].model_copy(update={"cache_breakpoint": True}),)
    if "system" in chosen:
        update["system"] = request.system[:-1] + (request.system[-1].model_copy(update={"cache_breakpoint": True}),)
    for place, index in (("tail", tail), ("anchor", anchor)):
        if place in chosen:
            part_index = _last_markable(messages[index])
            parts = list(messages[index].content)
            parts[part_index] = parts[part_index].model_copy(update={"cache_breakpoint": True})
            messages[index] = messages[index].model_copy(update={"content": tuple(parts)})
    update["messages"] = tuple(messages)
    return request.model_copy(update=update)


def _ttl(rule: ProviderCache, wanted: str) -> Optional[str]:
    if not rule.ttls:
        return None
    return wanted if wanted in rule.ttls else rule.ttls[0]


def apply_cache_policy(request: ModelRequest, rules: CacheRules, config: CacheConfig) -> ModelRequest:
    """The request, marked for the provider that will answer it.

    The rule is the one of the model's family, else of its provider (see ``capabilities``). A model with no rule gets the
    request back untouched. With ``mode="none"`` every mark, the cache key and the lifetime are taken off. A model whose host
    caches by itself (``implicit``) gets no marks but keeps the key: an adapter may send it so that later calls land on the
    same host, where the cache is. A provider that routes by a key (``key``) keeps the key and gets no marks.
    """
    rule = rules.for_model(request.model)
    if rule is None:
        return request
    clean = strip_breakpoints(request).model_copy(update={"cache_ttl": None})
    if config.mode == "none":
        return clean.model_copy(update={"cache_key": None})
    if rule.kind == "breakpoints":
        marked = _place_breakpoints(clean, rule.max_breakpoints)
        return marked.model_copy(update={"cache_ttl": _ttl(rule, config.ttl)})
    return clean  # "key" and "implicit": no marks, and the key stays for the adapter
