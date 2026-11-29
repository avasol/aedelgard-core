"""D1 — an MCP child that times out or dies must be REAPED, not left a zombie.

Named by the 1.28.52-mind boot verification (2026-11-02 17:58) and refused a release
on 2026-11-01 (tests/test_mcp.py::test_dead_server_raises).

Measured defect, at the source:
    c.call("slow", {"s": 30}, timeout=1.0)  ->  McpError
    /proc/<pid>/stat state: Z               <- unreaped zombie, parent is us
    c._proc.returncode: None                <- no wait() was ever called
    c._proc.stdout left open: True

Written first: every substantive assertion here fails against the pre-fix tree.
Spec: docs/SPEC_mcp_reap_and_strip_load.md §1.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from harness import mcp_host

SERVER = Path(__file__).resolve().parent / "test_mcp.py"

# A server that forks a long-lived GRANDCHILD, so a fix that kills only the child pid
# is caught. Reports the grandchild's pid through a tool call.
FORK_SERVER = r'''
import os, sys, time
from harness.mcp_server import Server

s = Server("forker")

@s.tool("spawn", "Fork a long-lived grandchild and report its pid.", {"type": "object", "properties": {}})
def spawn(args):
    pid = os.fork()
    if pid == 0:
        # the grandchild: survives its parent unless the GROUP is killed
        time.sleep(300)
        os._exit(0)
    return str(pid)

@s.tool("slow", "Sleep.", {"type": "object", "properties": {"s": {"type": "number"}}})
def slow(args):
    time.sleep(args.get("s", 30))
    return "late"

if __name__ == "__main__":
    s.run()
'''


def _proc_state(pid):
    """'absent' | 'zombie' | 'alive' — read from the OS, not from the object."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text().split()
    except (FileNotFoundError, ProcessLookupError):
        return "absent"
    return "zombie" if stat[2] == "Z" else "alive"


def _server_file(tmp_path, source=None):
    p = tmp_path / "srv.py"
    p.write_text(source or SERVER.read_text().split("SERVER = r'''", 1)[1].split("'''", 1)[0],
                 encoding="utf-8")
    return p


def _client(tmp_path, source=None, timeout=5.0):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    env = mcp_host.child_env("acme", data, {"acme": "ac-1"})
    c = mcp_host.McpClient(mcp_host.server_command(_server_file(tmp_path, source)),
                           env=env, cwd=data, timeout=timeout)
    c.start()
    return c


def test_timeout_reaps_the_child(tmp_path):
    """The timeout path must leave the child GONE — reaped and waited on."""
    c = _client(tmp_path)
    pid = c._proc.pid
    try:
        with pytest.raises(mcp_host.McpError):
            c.call("slow", {"s": 30}, timeout=1.0)
        assert c._proc.returncode is not None, (
            "no wait() was called on the timed-out child — it is unreaped")
        assert _proc_state(pid) == "absent", (
            f"child pid {pid} is still {_proc_state(pid)} after the timeout path")
    finally:
        c.close()


def test_kill_leaves_no_process_group_behind(tmp_path):
    """A forked grandchild must not survive the kill — kill the GROUP, not the pid."""
    c = _client(tmp_path, source=FORK_SERVER)
    try:
        grandchild = int(c.call("spawn", {})["content"][0]["text"])
        child = c._proc.pid
        assert _proc_state(grandchild) == "alive", "the grandchild did not start"

        c._kill()
        time.sleep(0.4)

        assert _proc_state(grandchild) == "absent", (
            f"grandchild pid {grandchild} survived the kill — only the child pid was "
            f"killed, not its process group (the child is {_proc_state(child)})")
    finally:
        c.close()


def test_kill_is_idempotent_and_safe(tmp_path):
    """Never raise, and safe when there is nothing to kill."""
    c = _client(tmp_path)
    try:
        c._kill()
        c._kill()          # twice must not raise
    finally:
        c.close()

    fresh = mcp_host.McpClient([sys.executable, "-c", "pass"], os.environ.copy(),
                               str(tmp_path))
    fresh._kill()          # never started: _proc is None
    fresh.close()          # and close() on a never-started client must not raise


def test_close_reaps_and_closes_pipes(tmp_path):
    """close() must reap the child and release both pipes."""
    c = _client(tmp_path)
    pid = c._proc.pid
    c.close()
    assert c._proc.returncode is not None, "close() did not wait on the child"
    assert _proc_state(pid) == "absent", "close() left the child unreaped"
    assert c._proc.stdin.closed, "close() left the child's stdin open"
    assert c._proc.stdout.closed, "close() left the child's stdout open"


def test_kill_reaps_a_still_running_child(tmp_path):
    """The hard case: a child that is ALIVE when the kill is issued.

    This is the load race behind tests/test_mcp.py::test_dead_server_raises, which
    asserts `not c.alive()` after a McpError and reproduces at 5/14 runs under 16-way
    CPU contention (measured 2026-11-02: `assert not True`).

    It must be a STILL-RUNNING child, not one that already exited: CPython's
    Popen.kill() calls poll() internally, so a bare kill() reaps an ALREADY-DEAD child as
    a side effect (verified: rc becomes the real 3, not -9). Asserting on the easy case
    therefore passes pre-fix for the wrong reason — the trap this test exists to close.
    """
    c = _client(tmp_path)
    pid = c._proc.pid
    try:
        with pytest.raises(mcp_host.McpError):
            c.call("slow", {"s": 30}, timeout=1.0)   # still running when killed
        assert c._proc.returncode is not None, (
            "no wait() was called, so the child was never reaped")
        assert _proc_state(pid) == "absent", (
            f"child pid {pid} was still {_proc_state(pid)} before alive() was ever "
            f"consulted — the kill is racing the assertion that follows it")
        assert c.alive() is False
    finally:
        c.close()


def test_lifecycle_fix_does_not_change_the_protocol(tmp_path):
    """The fix is lifecycle only: env gating, stdio and tool listing are untouched."""
    c = _client(tmp_path)
    try:
        assert c.server_info.get("name") == "acme"
        names = {t["name"] for t in c.list_tools()}
        assert {"echo", "boom", "slow"} <= names
        r = c.call("echo", {"text": "hi"})
        assert r["isError"] is False
        assert r["content"] == [{"type": "text", "text": "echo:hi"}]
        assert "SECRET_PARENT" not in c.env
    finally:
        c.close()
