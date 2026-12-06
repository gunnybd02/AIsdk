"""The gateway server: a local HTTP server that agent harnesses point at instead of OpenRouter.

Claude Code: ``ANTHROPIC_BASE_URL=http://127.0.0.1:8787``. opencode and other OpenAI-style tools: base URL
``http://127.0.0.1:8787/v1``. Every request under ``/v1`` is forwarded to the upstream with the same path; answers, streamed or
not, come back unchanged, piece by piece. On the way, the decisions of ``aisdk.core.gateway`` are applied: the route's hosts, cache
marks for the families that need them, the cache key when asked. Each model call becomes one line of the ledger (JSON lines),
written before the last bytes of the answer reach the harness. Once the ledger's known cost reaches ``max_usd``, model calls are
refused with an error in the harness's own format, without calling upstream.

The API key: read from the variables named in ``key_env`` and sent as ``Authorization: Bearer``; when none is set, the caller's own
``Authorization`` (or ``x-api-key``) is passed on. Headers are never written to the ledger or the log.

This is the top of the package, like the CLI: it puts the core's decisions and the network together.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import IO, Callable, Mapping, Optional

from aisdk.contract.gateway import GatewayCall, GatewayConfig
from aisdk.core import gateway as core
from aisdk.core import observe
from aisdk.core.cachegroups import CacheGroups, Placement
from aisdk.core.cache.capabilities import CacheRules, load_rules

_HOP = {"host", "content-length", "connection", "accept-encoding", "transfer-encoding", "keep-alive", "proxy-connection",
        "authorization", "x-api-key"}
TAG_CHARS = 200  # the most of a tag a request header may give
_MODEL_WIRES = ("anthropic", "openai", "responses")


class Ledger:
    """The JSON-lines file of calls. Appends one line per call under a lock; keeps the running total of known costs."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.calls: list[GatewayCall] = []
        if path.exists():
            self.calls = core.read_ledger(path.read_text(encoding="utf-8").splitlines())
        self.spent = core.spent(self.calls)
        self.run_spent = core.spent_by_run(self.calls)

    def add(self, call: GatewayCall) -> None:
        line = call.model_dump_json() + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as out:
                out.write(line)
            self.calls.append(call)
            self.spent += call.cost_usd or 0.0
            if call.run:
                self.run_spent[call.run] = self.run_spent.get(call.run, 0.0) + (call.cost_usd or 0.0)


class Gateway:
    def __init__(self, config: GatewayConfig, *, rules: Optional[CacheRules] = None, environ: Optional[Mapping[str, str]] = None,
                 ledger: Optional[Path] = None, log: Optional[Callable[[str], None]] = None) -> None:
        self.config = config
        self.rules = rules or load_rules()
        environ = os.environ if environ is None else environ
        self._key = next((environ[name] for name in config.key_env if environ.get(name)), None)
        self.ledger = Ledger(Path(ledger or config.ledger))
        self.hosts = core.HostTracker()
        self.agents = core.AgentNamer()
        self.groups = CacheGroups(config.cache.group_size)
        self.warmup_wait_s = 60.0  # how long a later session's first call waits for its group's leader
        self._groups_lock = threading.Lock()
        self._warm: dict[str, threading.Event] = {}
        self._observe_lock = threading.Lock()
        self.observe_tags = {name: _expand(value, environ) for name, value in config.observe_output.tags.items()}
        self._tag_headers = {header.lower(): name for name, header in config.observe_output.tags_from_headers.items()}
        self._run_header = config.run_header.lower() if config.max_usd_per_run else None  # read only when runs have a budget
        self._log = log
        local = urllib.parse.urlparse(config.upstream).hostname in ("127.0.0.1", "localhost", "::1")
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({} if local else None))
        self._server: Optional[ThreadingHTTPServer] = None

    @property
    def has_key(self) -> bool:
        return self._key is not None

    # -------------------------------------------------------------- lifecycle

    @property
    def port(self) -> int:
        assert self._server is not None, "not started"
        return self._server.server_address[1]

    @property
    def base_url(self) -> str:
        host = self.config.host
        return f"http://{'[' + host + ']' if ':' in host else host}:{self.port}"

    def start(self) -> "Gateway":
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                gateway._handle(self)

            def do_GET(self) -> None:  # noqa: N802
                gateway._handle(self)

            def log_message(self, *args) -> None:
                pass

        server_class = ThreadingHTTPServer
        if ":" in self.config.host:
            import socket

            class V6(ThreadingHTTPServer):
                address_family = socket.AF_INET6

            server_class = V6
        self._server = server_class((self.config.host, self.config.port), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def serve_forever(self) -> None:
        """Run in this thread until interrupted."""
        self.start()
        try:
            while True:
                time.sleep(3600)
        finally:
            self.close()

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self) -> "Gateway":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()

    # -------------------------------------------------------------- one request

    def _headers(self, incoming: Mapping[str, str]) -> dict[str, str]:
        headers = {k: v for k, v in incoming.items()
                   if k.lower() not in _HOP and k.lower() not in self._tag_headers and k.lower() != self._run_header}
        headers["Accept-Encoding"] = "identity"
        lowered = {k.lower(): v for k, v in incoming.items()}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        elif lowered.get("authorization"):
            headers["Authorization"] = lowered["authorization"]
        elif lowered.get("x-api-key"):
            headers["Authorization"] = f"Bearer {lowered['x-api-key']}"
        return headers

    def _handle(self, handler: BaseHTTPRequestHandler) -> None:
        started, now = time.monotonic(), time.time()
        raw = handler.rfile.read(int(handler.headers.get("Content-Length") or 0)) if handler.command == "POST" else None
        path = handler.path
        wire = core.wire_of(path)
        body: Optional[dict] = None
        if raw and wire in _MODEL_WIRES:
            try:
                parsed = json.loads(raw)
                body = parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                body = None
        model = body.get("model") if body else None
        model = model if isinstance(model, str) else None
        route = core.route_for(model, self.config.routes)
        session = core.session_of(body, dict(handler.headers.items())) if body else None
        tags = {**self.observe_tags, **{self._tag_headers[k.lower()]: v[:TAG_CHARS] for k, v in handler.headers.items()
                                        if k.lower() in self._tag_headers}}
        system_hash, agent = self.agents.name(body, wire) if body else (None, None)
        bare_path = urllib.parse.urlparse(path).path

        run = next((v[:TAG_CHARS] for k, v in handler.headers.items() if k.lower() == self._run_header), None)
        run_spent = self.ledger.run_spent.get(run, 0.0) if run else 0.0
        over_run = run is not None and core.over_budget(run_spent, self.config.max_usd_per_run)
        if body is not None and (core.over_budget(self.ledger.spent, self.config.max_usd) or over_run):
            status, message = (core.refusal(wire, run_spent, self.config.max_usd_per_run or 0.0, run) if over_run else
                               core.refusal(wire, self.ledger.spent, self.config.max_usd or 0.0))
            self.ledger.add(GatewayCall(ts=now, wire=wire, path=bare_path, model=model, route=route.match if route else None,
                                        status=status, stream=bool(body.get("stream")), refused="budget",
                                        seconds=round(time.monotonic() - started, 3), system_hash=system_hash, agent=agent,
                                        session=core.session_key(session), run=run))
            self._say(f"refused {model}: budget {'of run ' + repr(run) if over_run else f'${self.config.max_usd:.2f}'} spent")
            _send(handler, status, "application/json", message)
            return

        placement = self._place(model, session) if body is not None else None
        if placement is not None and self.config.cache.warmup and placement.first and not placement.leader:
            self._warm_event(placement.key).wait(self.warmup_wait_s)  # the leader's first call fills the cache first
        group_key = placement.key if placement is not None and self.config.cache.key_scope == "group" else None
        marks = 0
        if body is not None:
            sent, marks = core.rewrite(body, wire, route, self.config.cache, self.rules, session, group_key)
            raw = json.dumps(sent).encode()
        else:
            sent = {}
        request = urllib.request.Request(self.config.upstream + path, data=raw, headers=self._headers(handler.headers),
                                         method=handler.command)
        reader = core.AnswerReader(wire)
        state = {"status": 502, "ttfb": 0.0, "done": False}

        def record() -> None:
            if body is None or state["done"]:
                return
            state["done"] = True
            seen = reader.seen
            before = self.hosts.see(session or seen.model or model, seen.host)
            failed = state["status"] >= 400
            call = GatewayCall(
                ts=now, wire=wire, path=bare_path, model=seen.model or model, route=route.match if route else None, host=seen.host,
                previous_host=before, status=state["status"], stream=bool(body.get("stream")), input_tokens=seen.input_tokens,
                cache_read_tokens=seen.cache_read_tokens, cache_write_tokens=seen.cache_write_tokens,
                output_tokens=seen.output_tokens, cost_usd=seen.cost_usd, ttfb_s=round(state["ttfb"], 3),
                seconds=round(time.monotonic() - started, 3), marks_added=marks, system_hash=system_hash, agent=agent,
                session=core.session_key(session), stream_end=state.get("stream_end"), answer_id=seen.answer_id,
                tool_calls=tuple(seen.tools.values()), run=run,
                last_event=reader.last_event if state.get("stream_end") else None,
                error=_error_text(state.get("error_body")) if failed else None,
                sent_keys=tuple(sorted(sent)) if failed else (),
            )
            self.ledger.add(call)
            self._observe(call, tags)
            cost = "?" if call.cost_usd is None else f"${call.cost_usd:.6f}"
            moved = f" HOST CHANGED from {call.previous_host}" if call.host_changed else ""
            if call.empty_answer:
                self._say(f"{call.status} {call.model} via {call.host or '?'}: empty answer (no token, no cost){moved}")
                return
            self._say(f"{call.status} {call.model} via {call.host or '?'}: in {call.input_tokens} (cached {call.cache_read_tokens}) "
                      f"out {call.output_tokens} {cost}{moved}")

        try:
            try:
                answer = self._opener.open(request, timeout=self.config.timeout_s)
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
                state["stream_end"], last = self._relay(answer, handler, reader, state, started)
                record()  # before the last line goes out: a harness that reads the ledger once its stream ends finds the call
                if last:
                    try:
                        handler.wfile.write(last)
                        handler.wfile.flush()
                    except OSError:
                        pass
            else:
                content = answer.read()
                state["ttfb"] = time.monotonic() - started
                reader.body(content)
                if state["status"] >= 400:
                    state["error_body"] = content
                record()
                handler.send_header("Content-Length", str(len(content)))
                handler.end_headers()
                handler.wfile.write(content)
        except (urllib.error.URLError, OSError) as broken:
            state["error_body"] = str(broken).encode()
            record()
            message = json.dumps({"type": "error", "error": {"type": "gateway_error", "message": f"aisdk gateway: {broken}"}})
            try:
                _send(handler, 502, "application/json", message.encode())
            except OSError:
                pass
        finally:
            if placement is not None and placement.first and placement.leader:
                self._warm_event(placement.key).set()  # done, or failed: the group's later sessions go on
        record()

    @staticmethod
    def _relay(answer: IO[bytes], handler: BaseHTTPRequestHandler, reader: core.AnswerReader, state: dict, started: float) -> tuple[str, bytes]:
        """Pass a streamed answer to the harness line by line, holding the last line back (the caller sends it once the call
        is in the ledger). Returns how the stream ended and that last line: ``complete`` (the closing event came),
        ``upstream_closed`` (the upstream stopped before it), ``harness_closed`` (the harness hung up; the upstream is closed
        too, so it stops generating), or ``upstream_error`` (reading from the upstream failed)."""
        pending = b""
        while True:
            try:
                line = answer.readline()
            except OSError:
                return "upstream_error", pending
            if not line:
                return ("complete" if reader.finished else "upstream_closed"), pending
            if not state["ttfb"]:
                state["ttfb"] = time.monotonic() - started
            reader.line(line)
            if pending:
                try:
                    handler.wfile.write(pending)
                    handler.wfile.flush()
                except OSError:
                    answer.close()
                    return "harness_closed", b""
            pending = line

    def _place(self, model: Optional[str], session: Optional[str]) -> Optional[Placement]:
        """The call's place in its cache group, when groups are on (a group key or the warm-up) and the call names its model
        and session."""
        cache = self.config.cache
        if not (model and session) or (cache.key_scope != "group" and not cache.warmup):
            return None
        with self._groups_lock:
            return self.groups.place(model, session)

    def _warm_event(self, key: str) -> threading.Event:
        with self._groups_lock:
            return self._warm.setdefault(key, threading.Event())

    def _observe(self, call: GatewayCall, tags: Mapping[str, str]) -> None:
        """Write the call's observation records to the sink, when ``observe`` is on. A sink that cannot be written to is said
        in the log; the call itself goes on."""
        if not self.config.observe:
            return
        lines = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in observe.records(call, self.config.observe_output,
                                                                                          tags))
        try:
            with self._observe_lock:
                sink = Path(self.config.observe_output.sink)
                sink.parent.mkdir(parents=True, exist_ok=True)
                with sink.open("a", encoding="utf-8") as out:
                    out.write(lines)
        except OSError as e:
            self._say(f"observe: cannot write {self.config.observe_output.sink}: {e.strerror or e}")

    def _say(self, line: str) -> None:
        if self._log:
            self._log(f"[gateway] {line}")


def _expand(value: str, environ: Mapping[str, str]) -> str:
    """A tag's value with each ``${NAME}`` replaced by that variable of the gateway's environment (empty when it is not set)."""
    return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: environ.get(m.group(1), ""), value)


def _error_text(raw: Optional[bytes]) -> Optional[str]:
    """The message of an upstream error body, cut short (it may echo part of the request: only the message is kept)."""
    if not raw:
        return None
    try:
        data = json.loads(raw)
        error = data.get("error") if isinstance(data, dict) else None
        message = error.get("message") if isinstance(error, dict) else error
        metadata = error.get("metadata") if isinstance(error, dict) else None
        raw_inner = metadata.get("raw") if isinstance(metadata, dict) else None
        text = " | ".join(str(x) for x in (message, raw_inner) if x)
    except (json.JSONDecodeError, UnicodeDecodeError, AttributeError):
        text = raw.decode("utf-8", "replace")
    return text[:500] or None


def _send(handler: BaseHTTPRequestHandler, status: int, kind: str, payload: bytes) -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", kind)
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)
