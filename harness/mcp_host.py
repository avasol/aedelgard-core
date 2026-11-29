"""MCP HOST — the body as an MCP client (SPEC_extensions.md §13.6).

Tools from code that is not ours run in their own process, speaking the Model
Context Protocol over stdio. This module spawns that child, hands it an empty
environment plus only the granted capability keys, and speaks newline-delimited
JSON-RPC 2.0 to it.

Stdlib only.
"""
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from harness import capabilities

PROTOCOL_VERSION = "2025-06-18"


class McpError(Exception):
    """Raised when the child cannot be reached, dies, or answers with an error."""


def child_env(ext_name, data_dir, granted):
    """The environment an MCP child starts with: nothing but what it needs.

    ``granted`` maps a capability slot to its key; only non-empty keys are
    exported, as ``AEDELGARD_KEY_<SLOT>``.
    """
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(data_dir),
        "AEDELGARD_EXT_NAME": ext_name,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    }
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    if not getattr(sys, "frozen", False):
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    if isinstance(granted, dict):
        for slot, key in granted.items():
            if key:
                env[capabilities.env_var(slot)] = key
    return env


def supported():
    """Whether this body can run an MCP server as a separate program.

    In source mode the interpreter is right here. A frozen body needs a Shell
    new enough to understand ``--run-mcp``; that Shell sets
    ``AEDELGARD_SHELL_RUN_MCP=1`` before handing off to the body.
    """
    if not getattr(sys, "frozen", False):
        return True
    return os.environ.get("AEDELGARD_SHELL_RUN_MCP") == "1"


def server_command(path):
    """How to run an MCP server file with the body's own interpreter."""
    if getattr(sys, "frozen", False):
        mind_root = str(Path(__file__).resolve().parents[1])
        return [sys.executable, "--run-mcp", mind_root, str(path)]
    return [sys.executable, str(path)]


class McpClient:
    """A live MCP child process."""

    def __init__(self, cmd, env, cwd, timeout=60.0):
        self.cmd = list(cmd)
        self.env = env
        self.cwd = cwd
        self.timeout = timeout
        self.server_info = {}
        self._proc = None
        self._queue = queue.Queue()
        self._reader = None
        self._next_id = 0
        self._closed = False
        self._lock = threading.Lock()

    # ── lifecycle ────────────────────────────────────────────────────────
    def start(self):
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            # Its OWN session, so the whole group can be killed on timeout. An MCP
            # server is arbitrary third-party code and may fork; killing only the
            # child pid would leave its children running (skills/
            # subprocess-timeout-orphan-proofing.md).
            kwargs["start_new_session"] = True
        self._proc = subprocess.Popen(
            self.cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=self.env,
            cwd=str(self.cwd),
            text=False,
            bufsize=0,
            **kwargs,
        )
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        result = self._request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "aedelgard-body"},
        }, timeout=self.timeout)
        self.server_info = result.get("serverInfo") or {}
        self._notify("notifications/initialized")
        return self

    def _read_loop(self):
        stream = self._proc.stdout
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                self._queue.put(msg)
        except Exception:
            pass
        finally:
            self._queue.put(None)  # EOF marker

    def _write(self, msg):
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise McpError("MCP server is not running")
        try:
            proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
            proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as exc:
            raise McpError(f"MCP server is not writable: {exc}")

    def _notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._write(msg)

    def _request(self, method, params, timeout):
        with self._lock:
            self._next_id += 1
            msg_id = self._next_id
            self._write({"jsonrpc": "2.0", "id": msg_id, "method": method,
                         "params": params})
            deadline = timeout
            end = time.monotonic() + deadline
            while True:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    self._kill()
                    raise McpError(f"MCP request {method!r} timed out")
                try:
                    msg = self._queue.get(timeout=remaining)
                except queue.Empty:
                    self._kill()
                    raise McpError(f"MCP request {method!r} timed out")
                if msg is None:
                    self._kill()
                    raise McpError("MCP server exited")
                if msg.get("id") != msg_id:
                    continue
                if "error" in msg:
                    err = msg.get("error") or {}
                    raise McpError(err.get("message") or "MCP error")
                return msg.get("result") or {}

    def _kill(self):
        """Terminate the child AND its group, then reap it. Never raises.

        A bare ``proc.kill()`` starts the child dying but does not wait: the process
        stays a zombie and its two pipes stay open for the life of the body, and a
        fork it spawned survives outright. So: terminate, wait briefly, then kill the
        GROUP, then wait again — the second wait is what reaps. Idempotent.
        """
        proc = self._proc
        if proc is None:
            return
        self._kill_group(proc)
        # Give it a moment to exit on SIGTERM before the group kill.
        try:
            proc.wait(timeout=2)
        except Exception:
            pass
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass
        # The reap. Without this the child is a zombie and returncode stays None.
        try:
            proc.wait(timeout=2)
        except Exception:
            pass
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except Exception:
            pass

    @staticmethod
    def _kill_group(proc):
        """SIGKILL the child's whole process group (POSIX) / process tree (Windows).

        Best-effort: the group may already be gone, or this may not be POSIX.
        """
        pid = getattr(proc, "pid", None)
        if pid is None:
            return
        if os.name == "nt":
            try:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=5)
            except Exception:
                pass
            return
        try:
            pgid = os.getpgid(pid)
        except Exception:
            return
        try:
            os.killpg(pgid, signal.SIGTERM)
        except Exception:
            pass
        try:
            os.killpg(pgid, signal.SIGKILL)
        except Exception:
            pass

    # ── protocol ─────────────────────────────────────────────────────────
    def list_tools(self):
        result = self._request("tools/list", {}, self.timeout)
        return result.get("tools") or []

    def call(self, name, args, timeout=None):
        if timeout is None:
            timeout = self.timeout
        result = self._request("tools/call", {"name": name, "arguments": args},
                               timeout)
        if "isError" not in result:
            result["isError"] = False
        return result

    def alive(self):
        return self._proc is not None and self._proc.poll() is None

    def close(self):
        if self._closed:
            return
        self._closed = True
        proc = self._proc
        if proc is None:
            return
        self._kill()
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except Exception:
            pass
        try:
            if proc.stderr is not None:
                proc.stderr.close()
        except Exception:
            pass
