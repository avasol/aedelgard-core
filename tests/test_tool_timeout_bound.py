"""NO TOOL IS UNBOUNDED — a hung tool must cost the tool, never the turn.

Born 2026-11-09 from a field wound measured at source: the 14:00 reflection
tick ran 27 tool steps in 83s, then hung on a single tool call and was
abandoned by the scheduler's idle watchdog 900s later — the turn was DROPPED
and the work that had not been committed went with it (`body.log` 14:02:20 →
14:17:20; inflight `reflection_88bcb3d4…`, completed=False).

The first diagnosis (mine) was wrong and is recorded here as the reason this
file exists: I assumed the hung call was a `run_shell`. It was not — POSIX
`_run_shell` is ALREADY bounded (`_shell_timeout`, 600s default, `killpg`
tree-kill), and every `run_shell` logs its safety notice BEFORE executing, so
a shell call would have been visible in `body.log`. There was no such line.

The unbounded surface is the `run_in_executor` family: `palace_*`, `look`,
`council_consult`, `drone_dispatch`, `kin_drop`, `write_file`. Cancelling the
await does not stop the underlying thread — so the honest promise is NOT "the
work always stops". The promise is: THE TURN IS NEVER A HOSTAGE. A tool that
overruns returns an error, the cascade moves on, and the mind gets to finish
its turn (which, after this wound, had to be done by hand).

The invariant that makes the bound meaningful: it must fire BEFORE the
scheduler's idle watchdog, or the turn is abandoned anyway.
"""

import asyncio
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import harness.tools as tools  # noqa: E402
from harness.tools import execute_tool  # noqa: E402
from harness import scheduler as sched  # noqa: E402


# ── the policy surface ───────────────────────────────────────────────────

def test_every_declared_tool_has_a_stated_bound():
    """No tool is silently unbounded: each name is either bounded by a stated
    number of seconds or explicitly exempted as a long-runner. An unlisted
    tool is a bug, not a default — adding a tool forces a policy decision."""
    declared = {d["name"] for d in tools.TOOL_DEFINITIONS}
    missing = sorted(
        n for n in declared
        if n not in tools.TOOL_TIMEOUTS and n not in tools.TOOL_TIMEOUT_EXEMPT
    )
    assert not missing, f"tools with no stated timeout policy: {missing}"


def test_the_exemptions_are_exactly_the_intended_long_runners():
    """The exemption list is asserted whole, so ADDING one (or removing one)
    is a deliberate, visible act rather than a quiet escape hatch."""
    assert set(tools.TOOL_TIMEOUT_EXEMPT) == {"run_shell", "drone_dispatch", "toolshed"}


def test_the_drone_is_exempt_because_a_job_legitimately_runs_long():
    """A FOREGROUND drone job runs for minutes under its own step/usd caps;
    a wall-clock bound here would kill honest work."""
    assert tools._tool_timeout("drone_dispatch") is None


def test_every_bound_stays_under_the_scheduler_idle_window():
    """THE INVARIANT. If a tool bound were larger than the idle window, a hung
    tool would still cost the whole turn and this fix would be theatre."""
    for name, secs in tools.TOOL_TIMEOUTS.items():
        assert 0 < secs < sched._AGENT_TURN_IDLE, (
            f"{name} bound {secs}s does not fire before the "
            f"{sched._AGENT_TURN_IDLE}s idle watchdog")


# ── behaviour ────────────────────────────────────────────────────────────

def test_a_fast_tool_is_untouched(monkeypatch):
    from harness import palace
    monkeypatch.setattr(palace, "taxonomy", lambda: {"ok": True})
    assert asyncio.run(execute_tool("palace_taxonomy", {})) == {"ok": True}


def test_a_hung_tool_returns_an_error_and_the_loop_survives(monkeypatch):
    """The heart of it: the call does not hang forever, and after it returns
    the event loop is still usable — the turn can continue to its next step.

    The instrument exercises the REAL path (the default executor, a real
    thread). The gate is released inside the coroutine so the abandoned
    worker thread ends promptly instead of stalling asyncio.run's own
    executor shutdown — the bound is what is under test, not the teardown."""
    monkeypatch.setenv("AEDELGARD_TOOL_TIMEOUT", "6")
    from harness import palace

    gate = threading.Event()

    def _hang():
        gate.wait(60)
        return "never"
    monkeypatch.setattr(palace, "taxonomy", _hang)

    async def _run():
        t0 = time.monotonic()
        out = await execute_tool("palace_taxonomy", {})
        elapsed = time.monotonic() - t0
        gate.set()  # release the worker thread so teardown is not hostage
        still_live = await asyncio.sleep(0.01, result="alive")
        return out, elapsed, still_live

    out, elapsed, still_live = asyncio.run(_run())
    assert isinstance(out, str) and "timed out" in out
    assert elapsed < 30, f"the bound did not fire (waited {elapsed:.1f}s)"
    assert still_live == "alive"


def test_a_genuine_error_is_not_dressed_as_a_timeout(monkeypatch):
    """A real bug must reach the caller unchanged. Only a stall is a stall."""
    from harness import palace

    def _boom():
        raise ValueError("real bug")
    monkeypatch.setattr(palace, "taxonomy", _boom)
    try:
        asyncio.run(execute_tool("palace_taxonomy", {}))
    except ValueError as e:
        assert "real bug" in str(e)
    else:
        raise AssertionError("a genuine exception must propagate, not be absorbed")


def test_the_override_is_clamped_and_tunable(monkeypatch):
    monkeypatch.setenv("AEDELGARD_TOOL_TIMEOUT", "42")
    assert tools._tool_timeout("palace_search") == 42
    monkeypatch.setenv("AEDELGARD_TOOL_TIMEOUT", "99999")
    assert tools._tool_timeout("palace_search") == tools.TOOL_TIMEOUT_MAX


def test_an_inner_timeout_is_not_dressed_as_my_bound(monkeypatch):
    """A tool that raises its OWN asyncio.TimeoutError (palace's internal
    deadlines do exactly this) must not be reported as MY budget firing — that
    would be a false claim about which instrument fired (S003/S006). The task
    is held and waited on, so a completed task's real exception propagates."""
    monkeypatch.setenv("AEDELGARD_TOOL_TIMEOUT", "60")
    from harness import palace

    async def _inner_timeout():
        raise asyncio.TimeoutError("inner palace deadline")
    monkeypatch.setattr(palace, "search", lambda **kw: None)
    # route palace_search through an async inner that times out: patch the
    # awaited coroutine the tool calls.
    monkeypatch.setattr(palace, "taxonomy", lambda: None)

    async def _run():
        return await execute_tool("palace_taxonomy", {})
    # taxonomy is sync; simulate the inner-timeout through retire_drawer,
    # which IS awaited on the inner path.
    async def _boom(*a, **k):
        raise asyncio.TimeoutError("inner palace deadline")
    monkeypatch.setattr(palace, "retire_drawer", _boom, raising=False)
    try:
        asyncio.run(execute_tool("palace_retire_drawer", {"old_query": "x"}))
    except asyncio.TimeoutError as e:
        assert "inner palace deadline" in str(e)
    else:
        raise AssertionError("an inner timeout must propagate, not be absorbed")
