"""The Anthropic Messages API as a ``ModelProvider``. Standard library only.

The adapter turns a ``ModelRequest`` into the body of ``POST /v1/messages`` and the answer back into a ``ModelResponse``.
Cache marks put on the request by the cache policy become ``cache_control`` blocks. Errors become the error classes of the
contract, so the retry and fallback middleware work without knowing Anthropic. The network is behind ``Transport``, so
tests give it canned answers; ``UrllibTransport`` is the real one.

What this adapter does not do yet: thinking blocks are skipped, not passed back; images and files are not sent.
"""
import asyncio
import json
import os
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, AsyncIterator, Mapping, Optional, Protocol, Sequence

from aisdk.contract.errors import (
    AuthError, ConfigError, InvalidRequestError, ModelError, ModelTimeoutError, RateLimitError, ServerError,
)
from aisdk.contract.messages import Part, TextPart, ToolCallPart, ToolResultPart
from aisdk.contract.model import ModelRequest, ModelResponse, StopReason, StreamChunk, split_model
from aisdk.core.cache.normalize import usage_from_anthropic

DEFAULT_BASE_URL = "https://api.anthropic.com"
DEFAULT_VERSION = "2023-06-01"


# --- the network ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class HttpResponse:
    """A whole answer: status, headers (names in lower case) and body."""

    status: int
    headers: Mapping[str, str]
    body: bytes


@dataclass
class StreamingResponse:
    """An answer whose body is still arriving: ``chunks`` are pieces of it, in order."""

    status: int
    headers: Mapping[str, str]
    chunks: AsyncIterator[bytes]


class TransportError(Exception):
    """The request did not get an answer (no connection, or no data in time)."""

    def __init__(self, message: str, *, timeout: bool = False) -> None:
        super().__init__(message)
        self.timeout = timeout


class Transport(Protocol):
    """Sends one POST. It never raises for an HTTP status: the adapter reads the status."""

    async def post(self, url: str, headers: Mapping[str, str], body: bytes, timeout: float) -> HttpResponse: ...

    async def open_stream(self, url: str, headers: Mapping[str, str], body: bytes, timeout: float) -> StreamingResponse: ...


class UrllibTransport:
    """The real network, with ``urllib``. Calls block, so they run in worker threads and never stop the event loop.

    ``timeout`` is how long to wait for data on the connection (to connect, and between two lines of a stream), not the
    total time of the call. ``use_env_proxy`` follows ``HTTP_PROXY``/``HTTPS_PROXY`` like most tools do.
    """

    def __init__(self, *, use_env_proxy: bool = True) -> None:
        handlers = [] if use_env_proxy else [urllib.request.ProxyHandler({})]
        self._opener = urllib.request.build_opener(*handlers)

    def _open(self, url: str, headers: Mapping[str, str], body: bytes, timeout: float) -> Any:
        request = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
        try:
            return self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as e:  # an HTTP status is an answer, not a failure of the transport
            return e
        except (TimeoutError, socket.timeout):
            raise TransportError(f"no answer within {timeout} seconds", timeout=True) from None
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                raise TransportError(f"no answer within {timeout} seconds", timeout=True) from None
            raise TransportError(f"could not connect: {e.reason}") from None
        except OSError as e:
            raise TransportError(f"could not connect: {e}") from None

    @staticmethod
    def _head(response: Any) -> tuple[int, dict[str, str]]:
        status = getattr(response, "status", None) or response.code
        return int(status), {k.lower(): v for k, v in response.headers.items()}

    def _post_sync(self, url: str, headers: Mapping[str, str], body: bytes, timeout: float) -> HttpResponse:
        response = self._open(url, headers, body, timeout)
        try:
            data = response.read()
        except (TimeoutError, socket.timeout):
            raise TransportError(f"no data within {timeout} seconds", timeout=True) from None
        except OSError as e:
            raise TransportError(f"the connection broke: {e}") from None
        finally:
            response.close()
        status, head = self._head(response)
        return HttpResponse(status=status, headers=head, body=data)

    async def post(self, url: str, headers: Mapping[str, str], body: bytes, timeout: float) -> HttpResponse:
        return await asyncio.to_thread(self._post_sync, url, headers, body, timeout)

    @staticmethod
    def _read_line(response: Any, timeout: float) -> bytes:
        try:
            return response.readline()
        except (TimeoutError, socket.timeout):
            raise TransportError(f"no data within {timeout} seconds", timeout=True) from None
        except OSError as e:
            raise TransportError(f"the connection broke: {e}") from None

    async def open_stream(self, url: str, headers: Mapping[str, str], body: bytes, timeout: float) -> StreamingResponse:
        response = await asyncio.to_thread(self._open, url, headers, body, timeout)
        status, head = self._head(response)

        async def chunks() -> AsyncIterator[bytes]:
            try:
                while True:
                    line = await asyncio.to_thread(self._read_line, response, timeout)
                    if not line:
                        return
                    yield line
            finally:
                # closing can wait for a read that is still blocked, so it is not waited for here
                asyncio.get_running_loop().run_in_executor(None, response.close)

        return StreamingResponse(status=status, headers=head, chunks=chunks())


# --- errors --------------------------------------------------------------------------------------------------------
def _error_message(body: bytes) -> str:
    try:
        data = json.loads(body)
        message = data["error"]["message"]
        if isinstance(message, str) and message:
            return message
    except (ValueError, KeyError, TypeError):
        pass
    return body.decode("utf-8", "replace").strip()[:200] or "no details"


def _retry_after(headers: Mapping[str, str]) -> Optional[float]:
    try:
        value = float(headers.get("retry-after", ""))
    except ValueError:
        return None
    return value if value >= 0 else None


def _error_for_status(status: int, headers: Mapping[str, str], body: bytes) -> ModelError:
    lowered = {k.lower(): v for k, v in headers.items()}
    detail = f"Anthropic API {status}: {_error_message(body)}"
    wait = _retry_after(lowered)
    if status == 429:
        return RateLimitError(detail, status=status, retry_after=wait)
    if status in (401, 403):
        return AuthError(detail, status=status)
    if status == 408 or status >= 500:
        return ServerError(detail, status=status, retry_after=wait)
    if 400 <= status < 500:
        return InvalidRequestError(detail, status=status)
    return ServerError(detail, status=status)


_ERROR_TYPES = {
    "overloaded_error": ServerError, "api_error": ServerError, "rate_limit_error": RateLimitError,
    "authentication_error": AuthError, "permission_error": AuthError, "invalid_request_error": InvalidRequestError,
    "not_found_error": InvalidRequestError, "request_too_large": InvalidRequestError,
}


def _error_for_event(error: Mapping[str, Any]) -> ModelError:
    kind = str(error.get("type", "error"))
    return _ERROR_TYPES.get(kind, ServerError)(f"Anthropic API {kind}: {error.get('message', 'no details')}")


def _transport_error(error: TransportError) -> ModelError:
    return ModelTimeoutError(str(error)) if error.timeout else ServerError(str(error))


def _loads(body: bytes) -> Mapping[str, Any]:
    try:
        data = json.loads(body)
    except ValueError:
        raise ServerError("Anthropic answered with something that is not JSON") from None
    if not isinstance(data, dict):
        raise ServerError("Anthropic answered with something that is not a JSON object")
    return data


# --- streaming -----------------------------------------------------------------------------------------------------
async def _sse_events(chunks: AsyncIterator[bytes]) -> AsyncIterator[tuple[str, str]]:
    """Server-sent events as ``(event name, data)``. Pieces may split a line anywhere."""
    buffer = b""
    event, data = "message", []
    async for chunk in chunks:
        buffer += chunk
        while b"\n" in buffer:
            raw, buffer = buffer.split(b"\n", 1)
            line = raw.rstrip(b"\r").decode("utf-8", "replace")
            if not line:
                if data:
                    yield event, "\n".join(data)
                event, data = "message", []
            elif line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].lstrip(" "))
    if data:
        yield event, "\n".join(data)


class _StreamState:
    """Builds the whole answer from the events of a stream, and turns them into chunks."""

    def __init__(self, model: str) -> None:
        self._model = model
        self._blocks: dict[int, dict[str, Any]] = {}
        self._tool_ordinal: dict[int, int] = {}
        self._usage: dict[str, Any] = {}
        self._stop: Optional[str] = None
        self._id: Optional[str] = None
        self._done = False

    def feed(self, event: str, data: str) -> list[StreamChunk]:
        try:
            payload = json.loads(data)
        except ValueError:
            raise ServerError("Anthropic sent an event that is not JSON") from None
        kind = payload.get("type") or event
        out: list[StreamChunk] = []
        if kind == "message_start":
            message = payload.get("message") or {}
            self._id = message.get("id")
            self._usage.update(message.get("usage") or {})
        elif kind == "content_block_start":
            index, block = payload["index"], payload.get("content_block") or {}
            if block.get("type") == "text":
                self._blocks[index] = {"type": "text", "text": block.get("text", "")}
                if block.get("text"):
                    out.append(StreamChunk(type="text_delta", text=block["text"]))
            elif block.get("type") == "tool_use":
                ordinal = len(self._tool_ordinal)
                self._tool_ordinal[index] = ordinal
                self._blocks[index] = {"type": "tool_use", "id": block.get("id", ""), "name": block.get("name", ""),
                                       "json": ""}
                out.append(StreamChunk(type="tool_call_delta", index=ordinal, call_id=block.get("id"),
                                       name=block.get("name"), arguments_delta=""))
        elif kind == "content_block_delta":
            index, delta = payload["index"], payload.get("delta") or {}
            block = self._blocks.get(index)
            if block is not None and delta.get("type") == "text_delta":
                block["text"] += delta.get("text", "")
                out.append(StreamChunk(type="text_delta", text=delta.get("text", "")))
            elif block is not None and delta.get("type") == "input_json_delta":
                block["json"] += delta.get("partial_json", "")
                out.append(StreamChunk(type="tool_call_delta", index=self._tool_ordinal[index],
                                       arguments_delta=delta.get("partial_json", "")))
        elif kind == "message_delta":
            self._stop = (payload.get("delta") or {}).get("stop_reason", self._stop)
            self._usage.update({k: v for k, v in (payload.get("usage") or {}).items() if v is not None})
        elif kind == "message_stop":
            self._done = True
        elif kind == "error":
            raise _error_for_event(payload.get("error") or {})
        return out

    def final(self) -> StreamChunk:
        if not self._done:
            raise ServerError("the stream ended before the answer was complete")
        parts: list[Part] = []
        for index in sorted(self._blocks):
            block = self._blocks[index]
            if block["type"] == "text":
                if block["text"]:
                    parts.append(TextPart(text=block["text"]))
            else:
                try:
                    arguments = json.loads(block["json"] or "{}")
                except ValueError:
                    raise ServerError(f"the arguments of the tool call {block['name']} are not JSON") from None
                parts.append(ToolCallPart(id=block["id"], name=block["name"], arguments=arguments))
        response = ModelResponse(model=self._model, content=tuple(parts), stop_reason=_stop_reason(self._stop),
                                 usage=usage_from_anthropic(self._usage), raw_id=self._id)
        return StreamChunk(type="done", response=response)


_STOP: dict[str, StopReason] = {"end_turn": "end_turn", "tool_use": "tool_use", "max_tokens": "max_tokens"}


def _stop_reason(value: Optional[str]) -> StopReason:
    return _STOP.get(value or "", "other")


# --- the provider --------------------------------------------------------------------------------------------------
class AnthropicProvider:
    """A ``ModelProvider`` for the Anthropic Messages API. The models are named ``anthropic/<model>``.

    Args:
        api_key: the key; by default the ``ANTHROPIC_API_KEY`` environment variable.
        base_url: where the API is.
        version: the ``anthropic-version`` header.
        beta: names for the ``anthropic-beta`` header, for features that are still in beta.
        timeout_s: how long to wait for data on the connection, to connect and between two lines of a stream.
        transport: how requests are sent; a test gives a fake one.
    """

    provider_id = "anthropic"

    def __init__(self, api_key: Optional[str] = None, *, base_url: str = DEFAULT_BASE_URL,
                 version: str = DEFAULT_VERSION, beta: Sequence[str] = (), timeout_s: float = 120.0,
                 transport: Optional[Transport] = None) -> None:
        key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise ConfigError("no Anthropic API key: pass api_key= or set ANTHROPIC_API_KEY")
        self._key = key
        self._url = base_url.rstrip("/") + "/v1/messages"
        self._version = version
        self._beta = tuple(beta)
        self._timeout = timeout_s
        self._transport: Transport = transport or UrllibTransport()

    # --- the request -----------------------------------------------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        headers = {"content-type": "application/json", "x-api-key": self._key, "anthropic-version": self._version}
        if self._beta:
            headers["anthropic-beta"] = ",".join(self._beta)
        return headers

    @staticmethod
    def _block(part: Part, mark: dict[str, str]) -> Optional[dict[str, Any]]:
        if isinstance(part, TextPart):
            if not part.text:
                return None
            block: dict[str, Any] = {"type": "text", "text": part.text}
            marked = part.cache_breakpoint
        elif isinstance(part, ToolCallPart):
            return {"type": "tool_use", "id": part.id, "name": part.name, "input": dict(part.arguments)}
        else:
            block = {"type": "tool_result", "tool_use_id": part.call_id, "content": part.content}
            if part.is_error:
                block["is_error"] = True
            marked = part.cache_breakpoint
        if marked:
            block["cache_control"] = mark
        return block

    def _body(self, request: ModelRequest, *, stream: bool) -> dict[str, Any]:
        mark: dict[str, str] = {"type": "ephemeral"}
        if request.cache_ttl == "1h":
            mark["ttl"] = "1h"
        messages = []
        for message in request.messages:
            blocks = [b for b in (self._block(p, mark) for p in message.content) if b is not None]
            if blocks:
                messages.append({"role": message.role, "content": blocks})
        body: dict[str, Any] = {"model": split_model(request.model)[1], "max_tokens": request.max_tokens,
                                "messages": messages}
        system = [b for b in (self._block(p, mark) for p in request.system) if b is not None]
        if system:
            body["system"] = system
        if request.tools:
            tools = []
            for tool in request.tools:
                entry: dict[str, Any] = {"name": tool.name, "input_schema": tool.input_schema}
                if tool.description:
                    entry["description"] = tool.description
                if tool.cache_breakpoint:
                    entry["cache_control"] = mark
                tools.append(entry)
            body["tools"] = tools
            if request.tool_choice:  # Anthropic has no JSON schema mode of its own here: response_format is not sent
                body["tool_choice"] = ({"type": request.tool_choice} if request.tool_choice in ("auto", "any", "none")
                                       else {"type": "tool", "name": request.tool_choice})
        if request.temperature is not None:
            body["temperature"] = request.temperature
        if stream:
            body["stream"] = True
        for key, value in request.extra.items():
            body.setdefault(key, value)
        return body

    def _payload(self, request: ModelRequest, *, stream: bool) -> bytes:
        return json.dumps(self._body(request, stream=stream), ensure_ascii=False).encode("utf-8")

    # --- the answer ------------------------------------------------------------------------------------------------
    @staticmethod
    def _parse(request: ModelRequest, data: Mapping[str, Any]) -> ModelResponse:
        parts: list[Part] = []
        try:
            for block in data.get("content") or []:
                if block.get("type") == "text" and block.get("text"):
                    parts.append(TextPart(text=block["text"]))
                elif block.get("type") == "tool_use":
                    parts.append(ToolCallPart(id=str(block["id"]), name=str(block["name"]),
                                              arguments=dict(block.get("input") or {})))
            return ModelResponse(model=request.model, content=tuple(parts), stop_reason=_stop_reason(data.get("stop_reason")),
                                 usage=usage_from_anthropic(data.get("usage") or {}), raw_id=data.get("id"))
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ServerError("Anthropic answered with a shape this adapter does not understand") from None

    async def complete(self, request: ModelRequest) -> ModelResponse:
        """One request, one whole answer."""
        try:
            response = await self._transport.post(self._url, self._headers(), self._payload(request, stream=False),
                                                  self._timeout)
        except TransportError as e:
            raise _transport_error(e) from None
        if response.status != 200:
            raise _error_for_status(response.status, response.headers, response.body)
        return self._parse(request, _loads(response.body))

    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamChunk]:
        """One request, the answer in pieces: text and tool call deltas, then one ``done`` chunk."""
        try:
            response = await self._transport.open_stream(self._url, self._headers(),
                                                         self._payload(request, stream=True), self._timeout)
            if response.status != 200:
                body = b"".join([chunk async for chunk in response.chunks])
                raise _error_for_status(response.status, response.headers, body)
            state = _StreamState(request.model)
            async for event, data in _sse_events(response.chunks):
                try:
                    pieces = state.feed(event, data)
                except (KeyError, TypeError, AttributeError):
                    raise ServerError("Anthropic sent an event with a shape this adapter does not understand") from None
                for chunk in pieces:
                    yield chunk
        except TransportError as e:
            raise _transport_error(e) from None
        yield state.final()
