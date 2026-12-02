"""Keeping a long conversation inside the model's window: a middleware that shortens what is SENT, never what is stored.

The saved conversation stays whole. Only the request that goes to the model is shortened, once its estimated size passes
``max_tokens``. Four strategies: ``none``; ``clear_tool_results`` (old tool results become a short note); ``window`` (the
oldest turns are dropped); ``summarize`` (they are replaced by a summary written by a model).

Two rules keep the result safe and cheap:

* a cut never separates a tool call from its result, and what is sent always starts with a plain user message;
* cuts move in steps of ``chunk`` messages, so the start of what is sent stays the same from one call to the next and the
  provider's cache keeps working between cuts. A summary is remembered by the content it covers, so it is paid for once.

Sizes are estimates (four characters a token), good enough to decide when to cut.
"""
import hashlib
import json
from typing import Awaitable, Callable, Optional, Sequence

from aisdk.contract.config import ContextConfig
from aisdk.contract.events import ContextCompacted
from aisdk.contract.messages import Message, TextPart, ToolCallPart, ToolResultPart
from aisdk.contract.model import ModelRequest, ModelResponse
from aisdk.contract.usage import Usage
from aisdk.core.pipeline import Handler, Middleware, emit

Summarizer = Callable[[ModelRequest], Awaitable[ModelResponse]]

CLEARED = "[result removed to save space]"
SUMMARY_HEADER = "Summary of the earlier conversation (the messages themselves were removed to save space):"
_INSTRUCTION = ("Summarise the conversation below for yourself, so you can carry on without it. Keep facts, decisions, "
                "names, numbers, open questions and what was done with tools. Be short.\n\n")


def estimate_tokens(messages: Sequence[Message], system: Sequence[TextPart] = ()) -> int:
    """A rough size: characters divided by four."""
    chars = sum(len(p.text) for p in system)
    for message in messages:
        for part in message.content:
            if isinstance(part, TextPart):
                chars += len(part.text)
            elif isinstance(part, ToolResultPart):
                chars += len(part.content)
            elif isinstance(part, ToolCallPart):
                chars += len(part.name) + len(json.dumps(part.arguments, default=str))
    return chars // 4


def _is_start(message: Message) -> bool:
    """A message a sent conversation may begin with: from the user, and not a message of tool results."""
    return message.role == "user" and not any(isinstance(p, ToolResultPart) for p in message.content)


def _cut_point(messages: Sequence[Message], wanted: int) -> int:
    """The nearest index at or after ``wanted`` where a sent conversation may begin (else the nearest before). 0 = none."""
    for index in range(max(wanted, 1), len(messages)):
        if _is_start(messages[index]):
            return index
    for index in range(min(wanted, len(messages)) - 1, 0, -1):
        if _is_start(messages[index]):
            return index
    return 0


def _clear_results(messages: Sequence[Message], count: int) -> tuple[Message, ...]:
    out = []
    for index, message in enumerate(messages):
        if index < count and any(isinstance(p, ToolResultPart) and p.content != CLEARED for p in message.content):
            parts = tuple(p.model_copy(update={"content": CLEARED}) if isinstance(p, ToolResultPart) else p
                          for p in message.content)
            message = Message(role=message.role, content=parts)
        out.append(message)
    return tuple(out)


def _render(messages: Sequence[Message]) -> str:
    lines = []
    for message in messages:
        for part in message.content:
            if isinstance(part, TextPart):
                lines.append(f"{message.role}: {part.text}")
            elif isinstance(part, ToolCallPart):
                lines.append(f"assistant called {part.name}({json.dumps(part.arguments, default=str)})")
            elif isinstance(part, ToolResultPart):
                lines.append(f"tool {'error' if part.is_error else 'result'}: {part.content}")
    return "\n".join(lines)


def _key(messages: Sequence[Message]) -> str:
    return hashlib.sha256(json.dumps([m.model_dump(mode="json") for m in messages], sort_keys=True).encode()).hexdigest()


def context_middleware(config: ContextConfig, summarize: Optional[Summarizer] = None) -> Middleware:
    """A model middleware that shortens the request when it is too big. ``summarize`` is needed for the ``summarize`` strategy.

    It goes before the cache middleware, so the cache sees the shortened request. The usage of a summary it had to write is
    added to the usage of the answer; a summary it already has costs nothing.
    """
    if config.strategy == "summarize" and summarize is None:
        raise ValueError("the summarize strategy needs a summarizer")
    memo: dict[str, tuple[str, Usage]] = {}

    def too_big(messages: Sequence[Message], system: Sequence[TextPart]) -> bool:
        return estimate_tokens(messages, system) > (config.max_tokens or 0)

    def wanted_cut(total: int, step: int) -> int:
        return ((total - config.keep_recent) // config.chunk + step) * config.chunk

    async def middleware(request: ModelRequest, nxt: Handler) -> ModelResponse:
        messages = request.messages
        if config.strategy == "none" or config.max_tokens is None or not too_big(messages, request.system):
            return await nxt(request)
        total = len(messages)
        before = estimate_tokens(messages, request.system)

        if config.strategy == "clear_tool_results":
            sent, dropped, step = messages, 0, 0
            while wanted_cut(total, step) > 0 and wanted_cut(total, step) <= total - config.keep_recent:
                sent = _clear_results(messages, wanted_cut(total, step))
                if not too_big(sent, request.system):
                    break
                step += 1
            if sent is messages:
                return await nxt(request)
            emit(ContextCompacted(strategy="clear_tool_results", dropped_messages=0, tokens_before=before,
                                  tokens_after=estimate_tokens(sent, request.system)))
            return await nxt(request.model_copy(update={"messages": sent}))

        # window and summarize: drop a leading part, in steps of chunk, starting where a conversation may begin
        cut, step = 0, 0
        while True:
            wanted = wanted_cut(total, step)
            if wanted <= 0 or wanted > total - 1:
                break
            cut = _cut_point(messages, wanted)
            if cut == 0 or not too_big(messages[cut:], request.system):
                break
            step += 1
        if cut == 0:
            return await nxt(request)

        kept, fresh_usage, summary_tokens = messages[cut:], None, 0
        if config.strategy == "summarize":
            key = _key(messages[:cut])
            if key not in memo:
                ask = ModelRequest(model=config.summary_model or request.model,
                                   messages=(Message.user(_INSTRUCTION + _render(messages[:cut])),),
                                   max_tokens=config.summary_max_tokens)
                answer = await summarize(ask)  # type: ignore[misc]
                memo[key] = (answer.text.strip() or "(nothing to remember)", answer.usage)
                fresh_usage = answer.usage
            text, _ = memo[key]
            summary_tokens = len(text) // 4
            first = kept[0]
            kept = (Message(role="user", content=(TextPart(text=f"{SUMMARY_HEADER}\n{text}"),) + first.content),) + kept[1:]
        emit(ContextCompacted(strategy=config.strategy, dropped_messages=cut, tokens_before=before,
                              tokens_after=estimate_tokens(kept, request.system), summary_tokens=summary_tokens))
        response = await nxt(request.model_copy(update={"messages": tuple(kept)}))
        if fresh_usage is not None:
            response = response.model_copy(update={"usage": response.usage.plus(fresh_usage)})
        return response

    return middleware
