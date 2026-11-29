"""CHANNEL SERVER — a tiny stdlib helper for channel authors (SPEC_channels.md §4).

A channel extension ships a Python file that builds a :class:`ChannelServer`,
registers a few handlers with the ``@srv.on(...)`` decorator and calls
``srv.run()``. The body runs that file in its own process and speaks
newline-delimited JSON-RPC 2.0 to it over stdio.

Stdlib only. Nothing but protocol messages is ever written to stdout.
"""
from __future__ import annotations

import json
import os
import sys
import threading


class ChannelServer:
    """A minimal channel stdio server."""

    def __init__(self):
        self._handlers = {}
        self._lock = threading.Lock()

    def on(self, method):
        """Register a handler for ``method``; returns the handler unchanged."""
        def decorator(fn):
            self._handlers[method] = fn
            return fn
        return decorator

    def key(self, slot):
        """The granted key for ``slot``, or None."""
        return os.environ.get("AEDELGARD_KEY_" + slot.upper().replace("-", "_"))

    # ── protocol ─────────────────────────────────────────────────────────
    def _write(self, msg):
        line = json.dumps(msg) + "\n"
        with self._lock:
            sys.stdout.write(line)
            sys.stdout.flush()

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._write(msg)

    def _result(self, msg_id, result):
        self._write({"jsonrpc": "2.0", "id": msg_id, "result": result})

    def _error(self, msg_id, code, message):
        self._write({"jsonrpc": "2.0", "id": msg_id,
                     "error": {"code": code, "message": message}})

    def _handle(self, msg):
        method = msg.get("method")
        msg_id = msg.get("id")
        handler = self._handlers.get(method)
        if msg_id is None:
            # a notification: call the handler, ignore the result
            if handler is not None:
                try:
                    handler(msg.get("params") or {})
                except Exception:
                    pass
            return
        if handler is None:
            self._error(msg_id, -32601, f"unknown method {method!r}")
            return
        try:
            result = handler(msg.get("params") or {})
        except Exception as exc:
            self._error(msg_id, -32000, str(exc))
            return
        self._result(msg_id, result if result is not None else {})

    def run(self):
        """Serve requests until stdin closes or ``shutdown`` arrives."""
        stream = sys.stdin.buffer
        for raw in iter(stream.readline, b""):
            line = raw.decode("utf-8", "replace").strip()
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
            if msg.get("method") == "shutdown":
                break
