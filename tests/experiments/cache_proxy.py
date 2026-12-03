"""A small local proxy between a coding agent CLI and OpenRouter's Anthropic-style API, for experiments on prompt caching.

It forwards every request under ``/v1`` unchanged and streams the answer back piece by piece, except that, by mode, it adds to the
body of a ``/v1/messages`` request:

* ``none``: nothing (a plain pass-through that only records);
* ``key``: ``prompt_cache_key``, so OpenRouter keeps the calls of one session on the host that holds their cache (sticky routing);
* ``pin``: the key and ``provider = {"only": [host], "allow_fallbacks": false}``, so every call goes to that one host.

For each call it records what the agent CLI does not show: the host that really answered (``provider`` in ``message_start``, or
in the body when not streamed), the usage and the cost OpenRouter charged (``message_delta``), the time to the first byte and in
all, and hashes of the tools and of the system prompt, so a change at the start of the prompt between runs is visible. The system
text of the first call is kept in memory only (``first_system``), for a caller that wants to see where it changed.

Headers are forwarded but never recorded: the ``Authorization`` placeholder is replaced by the network proxy on the way out.
It listens on 127.0.0.1 only.
"""
import hashlib
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

UPSTREAM = "https://openrouter.ai/api"
MODES = ("none", "key", "pin")
_HOP = {"host", "content-length", "connection", "accept-encoding", "transfer-encoding", "keep-alive", "proxy-connection"}


def rewrite(body: dict, mode: str, key: Optional[str] = None, pin: Optional[str] = None) -> dict:
    """The body to send upstream. Only the fields of the mode are added; the rest stays as the agent wrote it."""
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}")
    out = dict(body)
    if mode in ("key", "pin") and key:
        out["prompt_cache_key"] = key
    if mode == "pin":
        if not pin:
            raise ValueError("mode 'pin' needs a host")
        out["provider"] = {**(body.get("provider") or {}), "only": [pin], "allow_fallbacks": False}
    return out


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def system_text(body: dict) -> str:
    system = body.get("system")
    if isinstance(system, list):
        return "\n".join(block.get("text", "") for block in system if isinstance(block, dict))
    return system or ""


@dataclass
class Call:
    path: str
    status: int
    stream: bool
    host: Optional[str]
    model: Optional[str]
    input: int
    cache_read: int
    cache_write: int
    output: int
    cost: Optional[float]
    ttfb: float  # seconds to the first byte of the answer
    seconds: float
    tools_hash: str
    system_hash: str
    system_chars: int
    messages: int
    sent_key: bool
    sent_pin: bool


class _Usage:
    """Reads host, usage and cost out of the answer, line by line for a stream or whole for a body."""

    def __init__(self) -> None:
        self.host: Optional[str] = None
        self.model: Optional[str] = None
        self.usage: dict = {}

    def line(self, raw: bytes) -> None:
        text = raw.decode("utf-8", "replace").strip()
        if not text.startswith("data:"):
            return
        try:
            event = json.loads(text[5:].strip())
        except json.JSONDecodeError:
            return
        if event.get("type") == "message_start":
            message = event.get("message") or {}
            self.host = message.get("provider") or self.host
            self.model = message.get("model") or self.model
        elif event.get("type") == "message_delta" and event.get("usage"):
            self.usage = event["usage"]

    def body(self, raw: bytes) -> None:
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        if isinstance(data, dict):
            self.host, self.model, self.usage = data.get("provider"), data.get("model"), data.get("usage") or {}


class Proxy:
    def __init__(self, mode: str = "none", key: Optional[str] = None, pin: Optional[str] = None, upstream: str = UPSTREAM,
                 timeout: float = 600.0) -> None:
        rewrite({}, mode, key, pin or ("x" if mode == "pin" else None))  # check the mode early
        if mode == "pin" and not pin:
            raise ValueError("mode 'pin' needs a host")
        self.mode, self.key, self.pin, self.upstream, self.timeout = mode, key, pin, upstream.rstrip("/"), timeout
        self.calls: list[Call] = []
        self.first_system = ""
        self._lock = threading.Lock()
        local = urllib.parse.urlparse(self.upstream).hostname in ("127.0.0.1", "localhost")
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({} if local else None))
        self._server: Optional[ThreadingHTTPServer] = None

    # -------------------------------------------------------------- lifecycle

    @property
    def port(self) -> int:
        assert self._server is not None, "not started"
        return self._server.server_address[1]

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> "Proxy":
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                proxy._handle(self)

            def do_GET(self) -> None:  # noqa: N802
                proxy._handle(self)

            def log_message(self, *args) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self) -> "Proxy":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()

    # -------------------------------------------------------------- one request

    def _handle(self, handler: BaseHTTPRequestHandler) -> None:
        started = time.monotonic()
        raw = handler.rfile.read(int(handler.headers.get("Content-Length") or 0)) if handler.command == "POST" else None
        path = handler.path
        body: Optional[dict] = None
        if raw and urllib.parse.urlparse(path).path.rstrip("/").endswith("/v1/messages"):
            try:
                body = json.loads(raw)
            except json.JSONDecodeError:
                body = None
        if body is not None:
            sent = rewrite(body, self.mode, self.key, self.pin)
            raw = json.dumps(sent).encode()
        headers = {k: v for k, v in handler.headers.items() if k.lower() not in _HOP}
        headers["Accept-Encoding"] = "identity"
        request = urllib.request.Request(self.upstream + path, data=raw, headers=headers, method=handler.command)
        reader = _Usage()
        state = {"status": 502, "ttfb": 0.0, "done": False}

        def record() -> None:
            """Keep the call once, before the last bytes reach the agent, so a caller that has its answer also has the record."""
            if body is None or state["done"]:
                return
            state["done"] = True
            usage = reader.usage
            call = Call(
                path=urllib.parse.urlparse(path).path, status=state["status"], stream=bool(body.get("stream")), host=reader.host,
                model=reader.model or body.get("model"), input=int(usage.get("input_tokens") or 0),
                cache_read=int(usage.get("cache_read_input_tokens") or 0),
                cache_write=int(usage.get("cache_creation_input_tokens") or 0), output=int(usage.get("output_tokens") or 0),
                cost=None if usage.get("cost") is None else float(usage["cost"]), ttfb=round(state["ttfb"], 3),
                seconds=round(time.monotonic() - started, 3), tools_hash=digest(body.get("tools") or []),
                system_hash=digest(body.get("system") or ""), system_chars=len(system_text(body)),
                messages=len(body.get("messages") or []), sent_key=self.mode in ("key", "pin") and bool(self.key),
                sent_pin=self.mode == "pin",
            )
            with self._lock:
                if not self.calls:
                    self.first_system = system_text(body)
                self.calls.append(call)

        try:
            try:
                answer = self._opener.open(request, timeout=self.timeout)
            except urllib.error.HTTPError as failed:
                answer = failed
            state["status"] = answer.status if hasattr(answer, "status") else answer.code
            streamed = "text/event-stream" in (answer.headers.get("Content-Type") or "")
            handler.send_response(state["status"])
            for name, value in answer.headers.items():
                if name.lower() not in _HOP:
                    handler.send_header(name, value)
            if streamed:
                handler.send_header("Connection", "close")
                handler.end_headers()
                pending = b""
                while True:
                    line = answer.readline()
                    if not line:
                        break
                    if not state["ttfb"]:
                        state["ttfb"] = time.monotonic() - started
                    reader.line(line)
                    if pending:  # hold one line back, so the record is kept before the stream's last line goes out
                        handler.wfile.write(pending)
                        handler.wfile.flush()
                    pending = line
                record()
                handler.wfile.write(pending)
                handler.wfile.flush()
            else:
                content = answer.read()
                state["ttfb"] = time.monotonic() - started
                reader.body(content)
                record()
                handler.send_header("Content-Length", str(len(content)))
                handler.end_headers()
                handler.wfile.write(content)
        except (urllib.error.URLError, OSError) as broken:
            record()
            message = json.dumps({"type": "error", "error": {"type": "proxy_error", "message": str(broken)}}).encode()
            try:
                handler.send_response(502)
                handler.send_header("Content-Type", "application/json")
                handler.send_header("Content-Length", str(len(message)))
                handler.end_headers()
                handler.wfile.write(message)
            except OSError:
                pass
        record()

    def records(self) -> list[dict]:
        with self._lock:
            return [asdict(c) for c in self.calls]
