"""A small MCP server for tests: newline-delimited JSON-RPC on stdin and stdout, one request at a time.

Tools: echo, add, fail (isError), boom (JSON-RPC error), slow (sleeps), crash (exits mid-call), silent (never answers),
media (non-text content), note (writes to stderr).
Flags: --paginate (tools/list in two pages), --old-version (answers with protocol 2024-11-05), --bad-version,
--no-init-reply (never answers initialize), --die-on-list, --noise (prints a non-JSON line and a notification and a
server request before each answer), --stderr-hello.
"""
import json
import os
import sys
import time

FLAGS = set(sys.argv[1:])

TOOLS = [
    {"name": "echo", "description": "Repeat the text.", "inputSchema": {
        "type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "add", "description": "Add two numbers.", "inputSchema": {
        "type": "object", "properties": {"a": {"type": "number"}, "b": {"type": "number"}}, "required": ["a", "b"]}},
    {"name": "fail", "description": "Always reports an error.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "boom", "description": "Answers with a JSON-RPC error.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "slow", "description": "Sleep, then answer.", "inputSchema": {
        "type": "object", "properties": {"seconds": {"type": "number"}}}},
    {"name": "crash", "description": "Exit in the middle of a call.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "silent", "description": "Never answers.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "media", "description": "Returns an image and text.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "note", "description": "Writes to stderr.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "dotted.name", "description": "A name with a dot.", "inputSchema": {"type": "object", "properties": {}}},
]


def send(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def reply(request_id, result=None, error=None):
    if "--noise" in FLAGS:
        sys.stdout.write("this line is not json\n")
        send({"jsonrpc": "2.0", "method": "notifications/message", "params": {"level": "info", "data": "hello"}})
        send({"jsonrpc": "2.0", "id": 900 + int(request_id), "method": "ping"})
        sys.stdout.flush()
    send({"jsonrpc": "2.0", "id": request_id, **({"error": error} if error else {"result": result})})


def text(value):
    return {"content": [{"type": "text", "text": value}]}


def call(name, arguments):
    if name == "echo":
        return text(arguments["text"])
    if name == "add":
        return text(str(arguments["a"] + arguments["b"]))
    if name == "fail":
        return {"content": [{"type": "text", "text": "the thing went wrong"}], "isError": True}
    if name == "slow":
        time.sleep(arguments.get("seconds", 0.2))
        return text("slept")
    if name == "crash":
        os._exit(3)
    if name == "media":
        return {"content": [{"type": "image", "data": "AAAA", "mimeType": "image/png"}, {"type": "text", "text": "caption"}]}
    if name == "note":
        sys.stderr.write("a note on stderr\n")
        sys.stderr.flush()
        return text("noted")
    if name == "dotted.name":
        return text("dotted")
    return None


def main():
    if "--stderr-hello" in FLAGS:
        sys.stderr.write("fake server starting\n")
        sys.stderr.flush()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        message = json.loads(line)
        method, request_id = message.get("method"), message.get("id")
        if method == "initialize":
            if "--no-init-reply" in FLAGS:
                continue
            version = "2024-11-05" if "--old-version" in FLAGS else "1999-01-01" if "--bad-version" in FLAGS else \
                message["params"]["protocolVersion"]
            reply(request_id, {"protocolVersion": version, "capabilities": {"tools": {}},
                               "serverInfo": {"name": "fake", "version": "1"}})
        elif method == "tools/list":
            if "--die-on-list" in FLAGS:
                os._exit(4)
            cursor = message.get("params", {}).get("cursor")
            if "--paginate" in FLAGS:
                if cursor is None:
                    reply(request_id, {"tools": TOOLS[:3], "nextCursor": "page2"})
                else:
                    reply(request_id, {"tools": TOOLS[3:]})
            else:
                reply(request_id, {"tools": TOOLS})
        elif method == "tools/call":
            params = message["params"]
            if params["name"] == "silent":
                continue
            if params["name"] == "boom":
                reply(request_id, error={"code": -32000, "message": "kaboom"})
                continue
            result = call(params["name"], params.get("arguments", {}))
            if result is None:
                reply(request_id, error={"code": -32602, "message": f"unknown tool: {params['name']}"})
            else:
                reply(request_id, result)
        elif method is not None and request_id is not None:
            reply(request_id, error={"code": -32601, "message": "method not found"})


if __name__ == "__main__":
    main()
