"""THE REINS (2026-07-11) — no turn is ever a hostage.

Field wound: A Windows body hung "many minutes" on
`start /b python -m http.server 5000 >nul 2>&1 & ...` — the detached
grandchild inherited the shell's pipe, and the timeout's own drain blocked
on it. Two reins were forged:

1. run_shell kills the whole process TREE on timeout (own session/group),
   and abandons the pipe-drain rather than the turn.
2. A live turn can be HALTED: before each queued tool, or mid-tool by
   abandoning the wait. Synthesized tool_results keep tool_use pairs whole;
   a local assistant close keeps history alternating — no provider call.
"""

import asyncio
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

import harness.agent as ag  # noqa: E402
from harness.tools import _run_shell  # noqa: E402
from tower.app import create_tower  # noqa: E402


# ── rein 1: the hardened hand ────────────────────────────────────────────

def test_fast_command_unchanged():
    out = asyncio.run(_run_shell("echo hello"))
    assert out == "hello"


def test_timeout_kills_the_whole_tree(monkeypatch):
    """A backgrounded child holding our pipe must not outlive the timeout —
    the orphan-pipe hang, POSIX form."""
    monkeypatch.setenv("AEDELGARD_SHELL_TIMEOUT", "5")
    t0 = time.monotonic()
    out = asyncio.run(_run_shell("echo started; sleep 3131 &"))
    elapsed = time.monotonic() - t0
    assert "timed out" in out
    assert elapsed < 20, f"drain was held hostage for {elapsed:.0f}s"
    # the tree is dead — the backgrounded sleeper did not survive
    time.sleep(0.5)
    survivors = subprocess.run(["pgrep", "-f", "sleep 3131"],
                               capture_output=True).stdout
    assert not survivors, "the detached child survived the tree kill"


def test_timeout_message_teaches_the_detach_pattern(monkeypatch):
    monkeypatch.setenv("AEDELGARD_SHELL_TIMEOUT", "5")
    out = asyncio.run(_run_shell("sleep 3132"))
    assert "process tree" in out and "FILE" in out


# ── rein 2: the halt ─────────────────────────────────────────────────────

def _bare_agent():
    a = object.__new__(ag.GaladrielAgent)
    a._running_turns = set()
    a._halted_turns = set()
    a._turn_plans = {}
    a.memory = None
    a.working_dir = "."
    return a


def test_request_halt_only_bites_running_turns():
    a = _bare_agent()
    assert a.request_halt("ghost") is False
    a._running_turns.add("t1")
    assert a.request_halt("t1") is True
    assert a._halted("t1")


def test_haltable_execution_returns_result_when_unhalted(monkeypatch):
    async def quick(name, inputs, memory_manager=None, working_dir=None, **kw):
        return "quick-result"
    monkeypatch.setattr(ag, "execute_tool", quick)
    a = _bare_agent()
    out = asyncio.run(a._execute_tool_haltable("t1", "run_shell", {}))
    assert out == "quick-result"


def test_halt_abandons_a_hung_tool(monkeypatch):
    """The wait is abandoned within a beat of the halt — the turn is free
    even if the tool itself would have hung for minutes."""
    async def hung(name, inputs, memory_manager=None, working_dir=None, **kw):
        await asyncio.sleep(600)
        return "never"
    monkeypatch.setattr(ag, "execute_tool", hung)
    a = _bare_agent()
    a._running_turns.add("t1")

    async def scenario():
        async def pull_reins():
            await asyncio.sleep(0.7)
            a.request_halt("t1")
        t0 = time.monotonic()
        _, result = await asyncio.gather(
            pull_reins(),
            a._execute_tool_haltable("t1", "run_shell", {"command": "x"}),
        )
        return result, time.monotonic() - t0

    result, elapsed = asyncio.run(scenario())
    assert "[HALTED]" in result
    assert elapsed < 5


def test_flags_never_leak_between_turns(monkeypatch):
    """respond()'s finally releases both flags even when the inner turn
    raises — a halt can never poison a later turn."""
    a = _bare_agent()

    async def boom(user_message, channel_id, progress, turn_id, **kw):
        assert turn_id in a._running_turns
        a._halted_turns.add(turn_id)
        raise RuntimeError("provider exploded")
    a._respond_inner = boom

    with pytest.raises(RuntimeError):
        asyncio.run(ag.GaladrielAgent.respond(a, "hi", turn_id="t9"))
    assert "t9" not in a._running_turns
    assert "t9" not in a._halted_turns


# ── the tower endpoint ───────────────────────────────────────────────────

def test_halt_endpoint_keyless_door():
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    r = app.test_client().post("/api/chat/halt", json={"turn_id": "x"})
    assert r.status_code == 409


def test_halt_endpoint_reaches_the_agent():
    class Stub:
        def __init__(self):
            self.asked = None
        def request_halt(self, turn_id):
            self.asked = turn_id
            return True
    stub = Stub()
    app = create_tower(agent=stub, scheduler=None)
    app.config["TESTING"] = True
    c = app.test_client()
    assert c.post("/api/chat/halt", json={}).status_code == 400
    r = c.post("/api/chat/halt", json={"turn_id": "t42"})
    assert r.status_code == 200
    assert r.get_json()["halted"] is True
    assert stub.asked == "t42"
