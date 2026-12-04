"""A client for MCP servers (the Model Context Protocol), over stdio.

The server is a child process. Messages are JSON-RPC 2.0, one per line, on its stdin and stdout. The client sends
``initialize``, asks for the tools (``tools/list``, page by page), and later runs one with ``tools/call``. Each tool of the
server becomes a ``Tool`` named ``<server>__<tool>``, so the agent uses it like any other tool, and the policy,
approval and guards of the tool pipeline apply to it unchanged.

What this client does and does not do:

- It speaks protocol versions 2025-06-18, 2025-03-26 and 2024-11-05 (the server picks one it supports).
- Only tools. A server that asks the client for something (roots, sampling) gets "method not found".
- Text content is returned as it is. Other content (images, audio, resources) becomes a short placeholder line.
- Nothing here waits forever: every request has a time limit, and a server that dies turns every waiting call into an
  error the model can read.
- The server is a program the user chose to run. It is started with the user's environment plus ``env`` of its config.
"""
import asyncio
import json
import os
from typing import Any, Optional

from aisdk.contract.config import McpServerConfig
from aisdk.contract.errors import ConfigError, ToolError
from aisdk.contract.model import ToolSpec

SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
_LINE_LIMIT = 16 * 1024 * 1024  # a tool result can be a big line
_STDERR_KEPT = 2000


def _safe_name(server: str, tool: str) -> str:
    """The name the model sees. Model APIs allow letters, digits, ``_`` and ``-`` (at most 64)."""
    name = f"{server}__{''.join(c if c.isalnum() or c in '_-' else '_' for c in tool)}"
    if len(name) > 64:
        raise ConfigError(f"MCP tool name {name!r} is longer than 64 characters: rename the server or the tool")
    return name


def _text_of(result: dict[str, Any]) -> str:
    """The text of a ``tools/call`` result."""
    parts: list[str] = []
    for item in result.get("content") or []:
        kind = item.get("type")
        if kind == "text":
            parts.append(str(item.get("text", "")))
        elif kind == "resource" and isinstance(item.get("resource"), dict) and "text" in item["resource"]:
            parts.append(str(item["resource"]["text"]))
        elif kind == "resource_link":
            parts.append(f"[resource link: {item.get('uri', '')}]")
        elif kind == "resource":
            parts.append(f"[resource: {(item.get('resource') or {}).get('uri', '')}]")
        else:
            parts.append(f"[{kind} content: {item.get('mimeType', 'unknown type')}]")
    if not parts and result.get("structuredContent") is not None:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    return "\n".join(parts)


class McpTool:
    """One tool of an MCP server, as a ``Tool``."""

    def __init__(self, server: "McpServer", remote_name: str, description: str, input_schema: dict[str, Any]) -> None:
        self._server = server
        self._remote_name = remote_name
        self._spec = ToolSpec(name=_safe_name(server.name, remote_name), description=description,
                              input_schema=input_schema or {"type": "object", "properties": {}})

    @property
    def spec(self) -> ToolSpec:
        return self._spec

    async def call(self, arguments: dict[str, Any]) -> str:
        return await self._server.call_tool(self._remote_name, arguments)


class McpServer:
    """One MCP server: starts it, lists its tools, runs them, and stops it.

    Use it as ``async with McpServer(config) as server:`` or call ``start`` and ``close`` yourself. It belongs to the
    event loop that started it.
    """

    def __init__(self, config: McpServerConfig) -> None:
        self._config = config
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._reader: Optional["asyncio.Task[None]"] = None
        self._stderr_task: Optional["asyncio.Task[None]"] = None
        self._stderr = ""
        self._pending: dict[int, "asyncio.Future[dict[str, Any]]"] = {}
        self._next_id = 0
        self._closed = False
        self._exited = False  # the server's output ended: every later call fails at once instead of waiting for its timeout
        self._tools: list[McpTool] = []
        self.protocol_version = ""

    @property
    def name(self) -> str:
        return self._config.name

    async def __aenter__(self) -> "McpServer":
        await self.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    def tools(self) -> list[McpTool]:
        """The tools the server offered when it started."""
        return list(self._tools)

    # --- starting and stopping -------------------------------------------------------------------------------------
    async def start(self) -> None:
        """Start the process, shake hands, and list the tools. Raises ``ConfigError`` when it cannot."""
        if self._proc is not None:
            return
        env = {**os.environ, **self._config.env}
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self._config.command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, env=env, limit=_LINE_LIMIT)
        except OSError as e:
            raise ConfigError(f"MCP server {self.name!r} could not start ({' '.join(self._config.command)}): {e}") from e
        self._reader = asyncio.ensure_future(self._read_loop())
        self._stderr_task = asyncio.ensure_future(self._drain_stderr())
        try:
            reply = await self._request("initialize", {
                "protocolVersion": SUPPORTED_VERSIONS[0], "capabilities": {},
                "clientInfo": {"name": "aisdk", "version": "0.1.0.dev0"}})
            result = self._result_of(reply, "initialize")
            self.protocol_version = str(result.get("protocolVersion", ""))
            if self.protocol_version not in SUPPORTED_VERSIONS:
                raise ToolError(f"it speaks protocol version {self.protocol_version!r}; this client speaks "
                                + ", ".join(SUPPORTED_VERSIONS))
            self._send_nowait({"jsonrpc": "2.0", "method": "notifications/initialized"})
            self._tools = await self._list_tools()
        except ToolError as e:
            await self.close()
            raise ConfigError(f"MCP server {self.name!r} failed to start: {e}{self._stderr_hint()}") from e
        except BaseException:
            await self.close()
            raise

    async def close(self) -> None:
        """Stop the server: close its input, give it a moment, then end the process. Safe to call twice."""
        if self._closed and self._proc is None:
            return
        self._closed = True
        proc, self._proc = self._proc, None
        self._fail_pending("the MCP server was closed")
        if proc is not None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except Exception:
                pass
            for stop in (None, proc.terminate, proc.kill):
                if stop is not None:
                    try:
                        stop()
                    except ProcessLookupError:
                        pass
                try:
                    await asyncio.wait_for(proc.wait(), 2.0 if stop is None else 3.0)
                    break
                except asyncio.TimeoutError:
                    continue
        for task in (self._reader, self._stderr_task):
            if task is not None and not task.done():
                task.cancel()
        await asyncio.gather(*(t for t in (self._reader, self._stderr_task) if t is not None), return_exceptions=True)

    # --- tools -----------------------------------------------------------------------------------------------------
    async def _list_tools(self) -> list[McpTool]:
        tools: list[McpTool] = []
        cursor: Optional[str] = None
        seen: set[str] = set()
        while True:
            reply = await self._request("tools/list", {"cursor": cursor} if cursor else {})
            result = self._result_of(reply, "tools/list")
            for raw in result.get("tools") or []:
                tool = McpTool(self, raw["name"], raw.get("description") or raw.get("title") or "",
                               raw.get("inputSchema") or {})
                if tool.spec.name in seen:
                    raise ConfigError(f"MCP server {self.name!r} offers two tools that are named {tool.spec.name!r} here")
                seen.add(tool.spec.name)
                tools.append(tool)
            cursor = result.get("nextCursor")
            if not cursor:
                return tools

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        """Run a tool of the server. Raises ``ToolError`` for an error the model can read."""
        reply = await self._request("tools/call", {"name": name, "arguments": arguments})
        result = self._result_of(reply, f"tool {name}")
        text = _text_of(result)
        if result.get("isError"):
            raise ToolError(text or f"{name} failed")
        return text

    # --- the protocol ----------------------------------------------------------------------------------------------
    def _result_of(self, reply: dict[str, Any], what: str) -> dict[str, Any]:
        if "error" in reply:
            error = reply["error"] if isinstance(reply["error"], dict) else {}
            raise ToolError(f"MCP error {error.get('code', '?')} in {what}: {error.get('message', reply['error'])}")
        result = reply.get("result")
        if not isinstance(result, dict):
            raise ToolError(f"the answer to {what} has no result")
        return result

    async def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if self._proc is None or self._closed:
            raise ToolError(f"the MCP server {self.name!r} is not running")
        if self._exited:
            raise ToolError(self._exit_message())
        self._next_id += 1
        request_id = self._next_id
        future: "asyncio.Future[dict[str, Any]]" = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            await self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
            return await asyncio.wait_for(future, self._config.timeout_s)
        except asyncio.TimeoutError:
            self._cancel_notice(request_id, "timeout")
            raise ToolError(f"the MCP server {self.name!r} did not answer {method} within "
                            f"{self._config.timeout_s:g} seconds") from None
        except asyncio.CancelledError:
            self._cancel_notice(request_id, "the run was cancelled")
            raise
        finally:
            self._pending.pop(request_id, None)

    def _cancel_notice(self, request_id: int, reason: str) -> None:
        self._send_nowait({"jsonrpc": "2.0", "method": "notifications/cancelled",
                           "params": {"requestId": request_id, "reason": reason}})

    def _send_nowait(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.stdin.is_closing():
            return
        try:
            proc.stdin.write((json.dumps(message) + "\n").encode())
        except (OSError, RuntimeError):
            pass

    async def _send(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.stdin.is_closing():
            raise ToolError(f"the MCP server {self.name!r} is not running")
        if self._exited:
            raise ToolError(self._exit_message())
        try:
            proc.stdin.write((json.dumps(message) + "\n").encode())
            await proc.stdin.drain()
        except (OSError, RuntimeError) as e:
            raise ToolError(f"could not write to the MCP server {self.name!r}: {e}{self._stderr_hint()}") from e

    async def _read_loop(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        try:
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                try:
                    message = json.loads(line)
                except ValueError:
                    continue  # not JSON: the server printed something else on stdout; ignore it
                if not isinstance(message, dict):
                    continue
                if "method" in message:
                    if "id" in message:  # a request from the server: this client offers nothing
                        self._send_nowait({"jsonrpc": "2.0", "id": message["id"],
                                           "error": {"code": -32601, "message": "method not supported by this client"}})
                    continue  # a notification: nothing to do
                future = self._pending.get(message.get("id"))  # type: ignore[arg-type]
                if future is not None and not future.done():
                    future.set_result(message)
        except (asyncio.CancelledError, ValueError):
            pass  # closing, or a line over the limit (the pending calls fail below)
        finally:
            self._exited = True
            self._fail_pending(self._exit_message())

    def _exit_message(self) -> str:
        return f"the MCP server {self.name!r} exited{self._stderr_hint()}"

    async def _drain_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            while True:
                chunk = await proc.stderr.read(4096)
                if not chunk:
                    return
                self._stderr = (self._stderr + chunk.decode(errors="replace"))[-_STDERR_KEPT:]
        except asyncio.CancelledError:
            pass

    def _stderr_hint(self) -> str:
        tail = self._stderr.strip()
        return f" (its stderr: {tail[-300:]})" if tail else ""

    def _fail_pending(self, why: str) -> None:
        for future in list(self._pending.values()):
            if not future.done():
                future.set_exception(ToolError(why))
        self._pending.clear()
