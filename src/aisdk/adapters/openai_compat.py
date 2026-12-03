"""A model provider for APIs that speak OpenAI's Chat Completions: OpenRouter, OpenAI itself, and the many servers that copy it.

The models are named ``<provider id>/<model>``. For OpenRouter the model keeps its own slash: ``openrouter/deepseek/some-model``.

Two things matter when OpenRouter routes between hosts, and this adapter handles both:

* **Pin the host.** A prompt cache lives on one host. If a request lands on another, the cache is cold and the call costs
  full price. ``only``/``order`` and ``allow_fallbacks=False`` (options below) make OpenRouter use the hosts you name and
  nothing else. Every answer records who served it in ``ModelResponse.extra["served_by"]``, so a change of host is visible.
* **Send reasoning back unchanged.** A model that reasons returns ``reasoning_details``. The adapter keeps it in
  ``ModelResponse.extra``, the loop copies it into the assistant message, and the next request sends it back untouched,
  so the model carries on from where it left off and the prefix stays the same.

Options (``AgentConfig.provider_options["openrouter"]``, or the ``options`` argument): ``only``, ``order``, ``ignore``,
``allow_fallbacks``, ``sort``, ``require_parameters``, ``data_collection`` (the OpenRouter ``provider`` object, by key);
``provider`` (a whole ``provider`` object, merged under those keys); ``reasoning`` (``True``, or an object such as
``{"effort": "low"}``); ``usage`` (ask OpenRouter for ``cost`` in the usage, default true for OpenRouter); ``body`` (more
fields for the request body); ``prompt_cache_key`` (send the request's cache key, default true for OpenAI and OpenRouter
only). A misspelt option is a ``ConfigError``, not a silent no-op.

Cache marks: when the cache policy marked a part (Claude, Gemini and Qwen need marks, see ``core/cache/rules.json``), that
message's content is sent as a list of text parts and the marked ones carry ``cache_control: {"type": "ephemeral"}`` (with
``"ttl": "1h"`` when asked). Marks on tool definitions are not sent: the documented places are message parts.
"""
import json
import os
from typing import Any, AsyncIterator, Mapping, Optional, Sequence

from aisdk.adapters.anthropic import (
    HttpResponse, Transport, TransportError, UrllibTransport, _error_message, _retry_after, _sse_events,
)
from aisdk.contract.errors import (
    AuthError, ConfigError, InvalidRequestError, ModelError, ModelTimeoutError, RateLimitError, ServerError,
)
from aisdk.contract.messages import Message, Part, TextPart, ToolCallPart, ToolResultPart
from aisdk.contract.model import ModelRequest, ModelResponse, StopReason, StreamChunk, split_model
from aisdk.contract.usage import Usage
from aisdk.core.cache.normalize import usage_from_openai

OPENROUTER_URL = "https://openrouter.ai/api/v1"
OPENAI_URL = "https://api.openai.com/v1"

_ROUTING_KEYS = ("only", "order", "ignore", "allow_fallbacks", "sort", "require_parameters", "data_collection")
_KNOWN_OPTIONS = {*_ROUTING_KEYS, "provider", "reasoning", "usage", "body", "prompt_cache_key"}
_SENDS_CACHE_KEY = {"openai", "openrouter"}  # other servers that copy the API may refuse a field they do not know
_STOP: Mapping[str, StopReason] = {"stop": "end_turn", "tool_calls": "tool_use", "function_call": "tool_use",
                                   "length": "max_tokens"}


# --- errors ---------------------------------------------------------------------------------------------------------
def _error_for_status(label: str, status: int, headers: Mapping[str, str], body: bytes) -> ModelError:
    detail = f"{label} API {status}: {_error_message(body)}"
    lowered = {k.lower(): v for k, v in headers.items()}
    wait = _retry_after(lowered)
    if status == 429:
        return RateLimitError(detail, status=status, retry_after=wait)
    if status in (401, 403):
        return AuthError(detail, status=status)
    if status == 402:
        return InvalidRequestError(detail + " (out of credits?)", status=status)
    if status == 408 or status >= 500:
        return ServerError(detail, status=status, retry_after=wait)
    if 400 <= status < 500:
        return InvalidRequestError(detail, status=status)
    return ServerError(detail, status=status)


def _error_in_body(label: str, error: Any) -> ModelError:
    """OpenRouter can answer 200 with an ``error`` object when the host failed after the stream started."""
    if isinstance(error, Mapping):
        code, message = error.get("code"), error.get("message", "no details")
    else:
        code, message = None, str(error)
    status = code if isinstance(code, int) else 0
    text = f"{label} API error{f' {status}' if status else ''}: {message}"
    if status == 429:
        return RateLimitError(text, status=status)
    if status in (401, 403):
        return AuthError(text, status=status)
    if 400 <= status < 500:
        return InvalidRequestError(text, status=status)
    return ServerError(text, status=status or None)


def _loads(label: str, body: bytes) -> Mapping[str, Any]:
    try:
        data = json.loads(body)
    except ValueError:
        raise ServerError(f"{label} answered with something that is not JSON") from None
    if not isinstance(data, dict):
        raise ServerError(f"{label} answered with something that is not a JSON object")
    return data


# --- reading an answer --------------------------------------------------------------------------------------------------
def _usage(raw: Any) -> Usage:
    if not isinstance(raw, Mapping):
        return Usage()
    usage = usage_from_openai(raw)
    details = raw.get("prompt_tokens_details")
    written = details.get("cache_write_tokens") if isinstance(details, Mapping) else None
    if isinstance(written, int) and not isinstance(written, bool) and written > 0 and not usage.cache_write_tokens:
        usage = usage.model_copy(update={"cache_write_tokens": min(written, max(0, usage.input_tokens - usage.cache_read_tokens))})
    cost = raw.get("cost")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost >= 0:
        usage = usage.model_copy(update={"cost_usd": float(cost)})
    return usage


def _arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        return dict(raw)
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return {"__invalid_json__": str(raw)}  # the tool's own check will refuse this and the model will read why
    return value if isinstance(value, dict) else {"__invalid_json__": str(raw)}


def _extra(data: Mapping[str, Any], message: Mapping[str, Any]) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    details = message.get("reasoning_details")
    if isinstance(details, list) and details:
        extra["reasoning_details"] = details
    if isinstance(data.get("provider"), str) and data["provider"]:
        extra["served_by"] = data["provider"]
    return extra


class OpenAICompatProvider:
    """A ``ModelProvider`` for Chat Completions.

    Args:
        provider_id: the first part of the model strings it serves (``openrouter``, ``openai``...).
        base_url: where the API is (the URL that ``/chat/completions`` is added to).
        api_key: the key. By default the first of ``api_key_env`` that is set. With a proxy that adds the real key, any
            placeholder text works.
        api_key_env: environment variable names to read the key from, in order.
        options: see the module description.
        headers: more request headers (OpenRouter likes ``HTTP-Referer`` and ``X-Title``).
        timeout_s: how long to wait for data on the connection, to connect and between two lines of a stream.
        transport: how requests are sent; a test gives a fake one.
    """

    def __init__(self, provider_id: str = "openai", *, base_url: str = OPENAI_URL, api_key: Optional[str] = None,
                 api_key_env: Sequence[str] = ("OPENAI_API_KEY",), options: Optional[Mapping[str, Any]] = None,
                 headers: Optional[Mapping[str, str]] = None, timeout_s: float = 120.0,
                 transport: Optional[Transport] = None) -> None:
        self.provider_id = provider_id
        self._label = {"openrouter": "OpenRouter", "openai": "OpenAI"}.get(provider_id, provider_id)
        key = api_key or next((os.environ[name] for name in api_key_env if os.environ.get(name)), None)
        if not key:
            raise ConfigError(f"no API key for {self._label}: pass api_key= or set {' or '.join(api_key_env)}")
        self._key = key
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._headers = dict(headers or {})
        self._timeout = timeout_s
        self._transport: Transport = transport or UrllibTransport()
        self._options = self._checked(options or {})
        self._send_cache_key = bool(self._options.get("prompt_cache_key", provider_id in _SENDS_CACHE_KEY))

    def _checked(self, options: Mapping[str, Any]) -> dict[str, Any]:
        unknown = sorted(set(options) - _KNOWN_OPTIONS)
        if unknown:
            raise ConfigError(f"unknown option for {self._label}: {', '.join(unknown)}; the options are "
                              f"{', '.join(sorted(_KNOWN_OPTIONS))}")
        return dict(options)

    # --- the request -----------------------------------------------------------------------------------------------
    def _request_headers(self) -> dict[str, str]:
        return {"content-type": "application/json", "authorization": f"Bearer {self._key}", **self._headers}

    @staticmethod
    def _text(parts: Sequence[Part]) -> str:
        return "".join(p.text for p in parts if isinstance(p, TextPart))

    @staticmethod
    def _content(parts: Sequence[Part], mark: Mapping[str, str]) -> Any:
        """The text of some parts as the API wants it: one string, or, when a part is marked for the cache, a list of text parts
        where the marked ones carry ``cache_control`` (the shape OpenRouter documents for Claude, Gemini and Qwen)."""
        texts = [p for p in parts if isinstance(p, TextPart) and p.text]
        if not any(p.cache_breakpoint for p in texts):
            return "".join(p.text for p in texts)
        return [{"type": "text", "text": p.text, **({"cache_control": dict(mark)} if p.cache_breakpoint else {})} for p in texts]

    def _messages(self, request: ModelRequest) -> list[dict[str, Any]]:
        mark = {"type": "ephemeral", **({"ttl": "1h"} if request.cache_ttl == "1h" else {})}
        out: list[dict[str, Any]] = []
        if self._text(request.system):
            out.append({"role": "system", "content": self._content(request.system, mark)})
        for message in request.messages:
            out.extend(self._message(message, mark))
        return out

    def _message(self, message: Message, mark: Mapping[str, str] = {"type": "ephemeral"}) -> list[dict[str, Any]]:  # noqa: B006
        text = self._text(message.content)
        if message.role == "assistant":
            entry: dict[str, Any] = {"role": "assistant", "content": self._content(message.content, mark) if text else None}
            calls = [p for p in message.content if isinstance(p, ToolCallPart)]
            if calls:
                entry["tool_calls"] = [{"id": c.id, "type": "function",
                                        "function": {"name": c.name, "arguments": json.dumps(c.arguments, ensure_ascii=False)}}
                                       for c in calls]
            if message.extra.get("reasoning_details"):
                entry["reasoning_details"] = message.extra["reasoning_details"]  # back as it came, not one character changed
            return [entry] if (text or calls or "reasoning_details" in entry) else []
        entries = [{"role": "tool", "tool_call_id": p.call_id,
                    "content": [{"type": "text", "text": p.content, "cache_control": dict(mark)}] if p.cache_breakpoint and p.content
                    else p.content}
                   for p in message.content if isinstance(p, ToolResultPart)]
        if text:
            entries.append({"role": "user", "content": self._content(message.content, mark)})
        return entries

    def _body(self, request: ModelRequest, *, stream: bool) -> dict[str, Any]:
        body: dict[str, Any] = {"model": split_model(request.model)[1], "messages": self._messages(request),
                                "max_tokens": request.max_tokens}
        if request.tools:
            body["tools"] = [{"type": "function", "function": {
                "name": t.name, **({"description": t.description} if t.description else {}), "parameters": t.input_schema}}
                for t in request.tools]
            if request.tool_choice:
                choice = request.tool_choice
                body["tool_choice"] = ({"any": "required"}.get(choice, choice) if choice in ("auto", "any", "none")
                                       else {"type": "function", "function": {"name": choice}})
        if request.response_format:  # OpenAI's JSON schema mode; OpenRouter passes it to hosts that support it
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": request.response_format.get("name", "output"), "schema": request.response_format.get("schema", {}),
                "strict": False}}
        if request.temperature is not None:
            body["temperature"] = request.temperature
        routing = dict(self._options.get("provider") or {})
        routing.update({key: self._options[key] for key in _ROUTING_KEYS if key in self._options})
        if routing:
            body["provider"] = routing
        reasoning = self._options.get("reasoning")
        if reasoning:
            body["reasoning"] = {"enabled": True} if reasoning is True else dict(reasoning)
        if request.cache_key and self._send_cache_key:  # keeps later calls on the host that holds the cache (OpenRouter: sticky routing)
            body["prompt_cache_key"] = request.cache_key
        if self.provider_id == "openrouter" and self._options.get("usage", True):
            body["usage"] = {"include": True}
        if stream:
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
        for key, value in {**self._options.get("body", {}), **request.extra}.items():
            body.setdefault(key, value)
        return body

    def _payload(self, request: ModelRequest, *, stream: bool) -> bytes:
        return json.dumps(self._body(request, stream=stream), ensure_ascii=False).encode("utf-8")

    # --- the answer ------------------------------------------------------------------------------------------------
    def _parse(self, request: ModelRequest, data: Mapping[str, Any]) -> ModelResponse:
        if data.get("error"):
            raise _error_in_body(self._label, data["error"])
        try:
            choice = (data.get("choices") or [])[0]
            if choice.get("error"):
                raise _error_in_body(self._label, choice["error"])
            message = choice.get("message") or {}
            parts: list[Part] = []
            if message.get("content"):
                parts.append(TextPart(text=str(message["content"])))
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                parts.append(ToolCallPart(id=str(call["id"]), name=str(function["name"]),
                                          arguments=_arguments(function.get("arguments"))))
            stop = _STOP.get(choice.get("finish_reason") or "", "other")
            if any(isinstance(p, ToolCallPart) for p in parts):
                stop = "tool_use"
            return ModelResponse(model=request.model, content=tuple(parts), stop_reason=stop, usage=_usage(data.get("usage")),
                                 raw_id=data.get("id"), extra=_extra(data, message))
        except ModelError:
            raise
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            raise ServerError(f"{self._label} answered with a shape this adapter does not understand") from None

    def _transport_error(self, error: TransportError) -> ModelError:
        return ModelTimeoutError(str(error)) if error.timeout else ServerError(str(error))

    async def complete(self, request: ModelRequest) -> ModelResponse:
        """One request, one whole answer."""
        try:
            response: HttpResponse = await self._transport.post(self._url, self._request_headers(),
                                                                self._payload(request, stream=False), self._timeout)
        except TransportError as e:
            raise self._transport_error(e) from None
        if response.status != 200:
            raise _error_for_status(self._label, response.status, response.headers, response.body)
        return self._parse(request, _loads(self._label, response.body))

    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamChunk]:
        """One request, the answer in pieces: text and tool call deltas, then one ``done`` chunk with the whole answer."""
        state = _StreamState(request.model, self._label)
        try:
            response = await self._transport.open_stream(self._url, self._request_headers(),
                                                         self._payload(request, stream=True), self._timeout)
            if response.status != 200:
                body = b"".join([chunk async for chunk in response.chunks])
                raise _error_for_status(self._label, response.status, response.headers, body)
            async for _, data in _sse_events(response.chunks):
                if data.strip() == "[DONE]":
                    break
                try:
                    pieces = state.feed(data)
                except (KeyError, TypeError, AttributeError, IndexError):
                    raise ServerError(f"{self._label} sent a chunk with a shape this adapter does not understand") from None
                for piece in pieces:
                    yield piece
        except TransportError as e:
            raise self._transport_error(e) from None
        yield state.final()


class _StreamState:
    """Collects the pieces of a streamed answer into the whole one."""

    def __init__(self, model: str, label: str) -> None:
        self._model = model
        self._label = label
        self._text: list[str] = []
        self._calls: dict[int, dict[str, str]] = {}
        self._details: list[dict[str, Any]] = []
        self._finish: Optional[str] = None
        self._usage: Any = None
        self._id: Optional[str] = None
        self._served_by: Optional[str] = None

    def _detail(self, piece: Mapping[str, Any]) -> None:
        """Join the fragments of one reasoning detail (same type and index); a detail without an index stands alone."""
        for known in self._details:
            if piece.get("index") is not None and (known.get("type"), known.get("index")) == (piece.get("type"), piece.get("index")):
                for field in ("text", "summary", "data"):
                    if isinstance(piece.get(field), str):
                        known[field] = (known.get(field) or "") + piece[field] if field != "data" else piece[field]
                for field, value in piece.items():
                    if field not in ("text", "summary", "data") and value is not None:
                        known[field] = value
                return
        self._details.append(dict(piece))

    def feed(self, data: str) -> list[StreamChunk]:
        event = json.loads(data)
        if event.get("error"):
            raise _error_in_body(self._label, event["error"])
        self._id = event.get("id") or self._id
        if isinstance(event.get("provider"), str):
            self._served_by = event["provider"]
        if event.get("usage"):
            self._usage = event["usage"]
        out: list[StreamChunk] = []
        for choice in event.get("choices") or []:
            if choice.get("error"):
                raise _error_in_body(self._label, choice["error"])
            delta = choice.get("delta") or {}
            if delta.get("content"):
                self._text.append(delta["content"])
                out.append(StreamChunk(type="text_delta", text=delta["content"]))
            for piece in delta.get("reasoning_details") or []:
                self._detail(piece)
            for call in delta.get("tool_calls") or []:
                index = int(call.get("index", 0))
                slot = self._calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                function = call.get("function") or {}
                slot["id"] = call.get("id") or slot["id"]
                slot["name"] = function.get("name") or slot["name"]
                slot["arguments"] += function.get("arguments") or ""
                out.append(StreamChunk(type="tool_call_delta", index=index, call_id=call.get("id"),
                                       name=function.get("name"), arguments_delta=function.get("arguments") or ""))
            if choice.get("finish_reason"):
                self._finish = choice["finish_reason"]
        return out

    def final(self) -> StreamChunk:
        parts: list[Part] = []
        text = "".join(self._text)
        if text:
            parts.append(TextPart(text=text))
        for index in sorted(self._calls):
            call = self._calls[index]
            parts.append(ToolCallPart(id=call["id"] or f"call_{index}", name=call["name"], arguments=_arguments(call["arguments"])))
        stop = "tool_use" if self._calls else _STOP.get(self._finish or "", "other")
        extra: dict[str, Any] = {}
        if self._details:
            extra["reasoning_details"] = self._details
        if self._served_by:
            extra["served_by"] = self._served_by
        response = ModelResponse(model=self._model, content=tuple(parts), stop_reason=stop, usage=_usage(self._usage),
                                 raw_id=self._id, extra=extra)
        return StreamChunk(type="done", response=response)
