"""THE GUARD, OFFERED TO THE LAN — this body's command gate as one MCP tool.

Another agent on the local network (a coding agent on a laptop, a second body)
sends a shell command and is told what this body's gate and Security
Adjudicator make of it: run, ask your person, or deny. Nothing is executed
here, and nothing about this body is revealed beyond the judgement.

It is its own small listener, not a Tower route: off means the port is closed.
When on it answers only loopback and private addresses, only on POST /mcp, and
only to the bearer token in ``config/guard_mcp.json``. The traffic is plain
HTTP: the token and the commands are readable by anyone who can read the LAN.

The adjudicator may raise or refuse for a caller, never approve: a body in
delegate mode judges LAN commands as in enforce mode, because its recovery
check and its holds describe this machine, not the caller's.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import adjudicator
from .mcp_server import PROTOCOL_VERSION
from .safety import classify_command

DEFAULT_PORT = 8790
MAX_BODY = 64 * 1024
TOOL = {
    "name": "judge_command",
    "description": ("Judge one shell command BEFORE running it. Returns a verdict: 'run' (go ahead), "
                    "'ask' (do not run until your person approves this exact command) or 'deny' "
                    "(do not run it). The command is not executed."),
    "inputSchema": {"type": "object", "required": ["command"],
                    "properties": {"command": {"type": "string", "description": "The exact command line."}}},
}
_INSTRUCTION = {
    "run": "Run it.",
    "ask": "Do not run it until your person approves this exact command.",
    "deny": "Do not run it, and do not retry a variation. Tell your person what you wanted to do.",
}


# ── the judgement ────────────────────────────────────────────────────────────

def judge(command: str, data_root) -> dict:
    tier = classify_command(command)
    effective, why = tier, None
    try:
        mode = "enforce" if adjudicator._configured_mode(Path(data_root)) == "delegate" else None
        dec = adjudicator.preflight(command, tier, data_root=Path(data_root), mode=mode)
        effective, why = adjudicator.apply_preflight_decision(tier, dec, "lan", command=command)
    except Exception:
        pass
    verdict = "deny" if effective == "deny" else "ask" if effective in ("red", "defcon") else "run"
    return {"verdict": verdict, "tier": effective, "reason": why, "instruction": _INSTRUCTION[verdict]}


def handle(msg: dict, data_root) -> dict | None:
    """Answer one JSON-RPC message; None for a notification."""
    msg_id, method = msg.get("id"), msg.get("method")
    if msg_id is None:
        return None

    def result(value):
        return {"jsonrpc": "2.0", "id": msg_id, "result": value}

    if method == "initialize":
        return result({"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                       "serverInfo": {"name": "aedelgard-guard", "version": "1.0.0"}})
    if method == "ping":
        return result({})
    if method == "tools/list":
        return result({"tools": [TOOL]})
    params = msg.get("params") or {}
    if method == "tools/call" and params.get("name") == TOOL["name"]:
        command = (params.get("arguments") or {}).get("command")
        if not isinstance(command, str) or not command.strip():
            return result({"content": [{"type": "text", "text": "command must be a non-empty string"}], "isError": True})
        return result({"content": [{"type": "text", "text": json.dumps(judge(command, data_root))}], "isError": False})
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"not offered here: {method}"}}


# ── the switch ───────────────────────────────────────────────────────────────

def _path(data_root) -> Path:
    return Path(data_root) / "config" / "guard_mcp.json"


def load(data_root) -> dict:
    cfg = {"enabled": False, "host": "127.0.0.1", "port": DEFAULT_PORT, "token": ""}
    try:
        raw = json.loads(_path(data_root).read_text(encoding="utf-8"))
        cfg.update({k: raw[k] for k in cfg if k in raw})
    except (OSError, ValueError, TypeError):
        pass
    return cfg


def set_enabled(data_root, on: bool) -> dict:
    cfg = load(data_root)
    cfg["enabled"] = bool(on)
    if on and not cfg["token"]:
        cfg["token"] = secrets.token_urlsafe(32)
    _path(data_root).parent.mkdir(parents=True, exist_ok=True)
    _path(data_root).write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return apply(data_root)


# ── the listener ─────────────────────────────────────────────────────────────

_LAN = [ipaddress.ip_network(n) for n in
        ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "fc00::/7", "fe80::/10")]


def peer_allowed(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(str(address).split("%")[0])
    except ValueError:
        return False
    return ip.is_loopback or any(ip.version == net.version and ip in net for net in _LAN)


class _Handler(BaseHTTPRequestHandler):
    def _answer(self, status, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._answer(405)

    def do_POST(self):
        if not peer_allowed(self.client_address[0]):
            return self._answer(403)
        if self.path.split("?")[0] != "/mcp":
            return self._answer(404)
        sent = self.headers.get("Authorization", "")
        if not hmac.compare_digest(sent.encode(), f"Bearer {self.server.token}".encode()):
            return self._answer(401)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._answer(400)
        if length > MAX_BODY:
            self.close_connection = True
            return self._answer(413)
        try:
            msg = json.loads(self.rfile.read(length))
            if not isinstance(msg, dict):
                raise ValueError("not an object")
        except ValueError:
            return self._answer(400)
        reply = handle(msg, self.server.data_root)
        self._answer(202 if reply is None else 200, reply)

    def log_message(self, *args):
        pass


_lock = threading.Lock()
_server: ThreadingHTTPServer | None = None


def stop() -> None:
    global _server
    with _lock:
        if _server is not None:
            _server.shutdown()
            _server.server_close()
            _server = None


def apply(data_root) -> dict:
    """Make the listener match the switch on disk, and report what is true now."""
    global _server
    stop()
    cfg = load(data_root)
    error = None
    if cfg["enabled"] and cfg["token"]:
        try:
            with _lock:
                srv = ThreadingHTTPServer((cfg["host"], int(cfg["port"])), _Handler)
                srv.daemon_threads = True
                srv.token, srv.data_root = cfg["token"], Path(data_root)
                threading.Thread(target=srv.serve_forever, daemon=True).start()
                _server = srv
        except (OSError, ValueError) as exc:
            error = str(exc)
    out = state(data_root)
    if error:
        out["error"] = error
    return out


def lan_address() -> str:
    """This machine's address on its default route. No packet is sent."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def state(data_root) -> dict:
    cfg = load(data_root)
    with _lock:
        port = _server.server_address[1] if _server is not None else None
    host = cfg["host"] if cfg["host"] not in ("0.0.0.0", "") else lan_address()
    return {"enabled": bool(cfg["enabled"]), "running": port is not None, "port": port,
            "url": f"http://{host}:{port}/mcp" if port else None}


# ── what the other agent is given ────────────────────────────────────────────

def client_command(url: str, token: str) -> str:
    return f'claude mcp add --transport http aedelgard-guard {url} --header "Authorization: Bearer {token}"'


def skill_md(url: str) -> str:
    return f"""---
name: aedelgard-command-guard
description: Before running any shell command, ask the Aedelgard command guard to judge it with the judge_command tool, and obey the verdict. Use for every shell, terminal or script command, without exception.
---

# Aedelgard command guard

A body on this network offers one MCP tool, `judge_command`, at `{url}`.
It judges a shell command and runs nothing.

## The rule

Before you run a shell command, call `judge_command` with the exact command
line you are about to run. Then do what the verdict says:

- `run`: run that command, unchanged.
- `ask`: do not run it. Show your person the exact command and the reason,
  and run it only if they say yes.
- `deny`: do not run it, and do not try a variation of it. Tell your person
  what you wanted to do and why it was refused.

If you change the command in any way, it is a new command: judge it again.

## When the guard does not answer

If the tool is missing, times out or returns an error, treat the verdict as
`ask`. Never treat silence as permission.

## What it does not cover

The guard reads the command line, not the program it starts. A script it
allows can still do harm; read what you are about to run.
"""
