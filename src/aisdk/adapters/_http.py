"""The HTTP both model adapters use: a transport that tests replace, the real one on ``urllib``, server-sent events, and
what an error answer says. Standard library only.
"""
import asyncio
import json
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, AsyncIterator, Mapping, Optional, Protocol

from aisdk.contract.errors import ModelError, ModelTimeoutError, ServerError


def json_payload(body: Mapping[str, Any]) -> bytes:
    """The body of a request as UTF-8 JSON, non-ASCII text kept as it is."""
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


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


# --- what an answer says ---------------------------------------------------------------------------------------------
def error_message(body: bytes) -> str:
    """The message of an error answer: ``error.message`` of its JSON when there is one, else the start of the body."""
    try:
        data = json.loads(body)
        message = data["error"]["message"]
        if isinstance(message, str) and message:
            return message
    except (ValueError, KeyError, TypeError):
        pass
    return body.decode("utf-8", "replace").strip()[:200] or "no details"


def retry_after(headers: Mapping[str, str]) -> Optional[float]:
    """The seconds a ``retry-after`` header asks to wait, or None."""
    try:
        value = float(headers.get("retry-after", ""))
    except ValueError:
        return None
    return value if value >= 0 else None


def transport_error(error: TransportError) -> ModelError:
    """The contract error for a request that got no answer: a timeout can be retried as such, the rest as a server error."""
    return ModelTimeoutError(str(error)) if error.timeout else ServerError(str(error))


# --- streams ------------------------------------------------------------------------------------------------------
async def sse_events(chunks: AsyncIterator[bytes]) -> AsyncIterator[tuple[str, str]]:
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
