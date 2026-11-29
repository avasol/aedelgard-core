"""MCP SERVER — a tiny stdlib helper for extension authors (SPEC_extensions.md §13.6).

An MCP extension ships a Python file that builds a :class:`Server`, registers a
few tools with the ``@s.tool(...)`` decorator and calls ``s.run()``. The body
runs that file in its own process and speaks newline-delimited JSON-RPC 2.0 to
it over stdio.

Stdlib only. Nothing but protocol messages is ever written to stdout.
"""
import json
import sys

PROTOCOL_VERSION = "2025-06-18"


class Server:
    """A minimal MCP stdio server."""

    def __init__(self, name, version="1.0.0"):
        self.name = name
        self.version = version
        self._tools = []
        self._handlers = {}

    def tool(self, name, description, input_schema):
        """Register a handler for ``name``; returns the handler unchanged."""
        def decorator(fn):
            self._tools.append({
                "name": name,
                "description": description,
                "inputSchema": input_schema,
            })
            self._handlers[name] = fn
            return fn
        return decorator

    # ── protocol ─────────────────────────────────────────────────────────
    def _write(self, msg):
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()

    def _result(self, msg_id, result):
        self._write({"jsonrpc": "2.0", "id": msg_id, "result": result})

    def _error(self, msg_id, code, message):
        self._write({"jsonrpc": "2.0", "id": msg_id,
                     "error": {"code": code, "message": message}})

    def _content(self, result):
        if isinstance(result, str):
            return [{"type": "text", "text": result}]
        if isinstance(result, list):
            return result
        return [{"type": "text", "text": json.dumps(result)}]

    def _handle(self, msg):
        method = msg.get("method")
        msg_id = msg.get("id")
        if msg_id is None:
            return  # a notification: nothing to answer
        if method == "initialize":
            self._result(msg_id, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": self.name, "version": self.version},
            })
        elif method == "tools/list":
            self._result(msg_id, {"tools": list(self._tools)})
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            arguments = params.get("arguments") or {}
            handler = self._handlers.get(name)
            if handler is None:
                self._error(msg_id, -32601, f"unknown tool {name!r}")
                return
            try:
                result = handler(arguments)
            except Exception as exc:
                self._result(msg_id, {
                    "content": [{"type": "text",
                                 "text": f"{type(exc).__name__}: {exc}"}],
                    "isError": True,
                })
                return
            self._result(msg_id, {"content": self._content(result),
                                  "isError": False})
        else:
            self._error(msg_id, -32601, f"unknown method {method!r}")

    def run(self):
        """Serve requests until stdin closes."""
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            try:
                self._handle(msg)
            except Exception:
                continue
