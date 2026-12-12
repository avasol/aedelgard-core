"""THE REINS, FORCED (2026-12-10). Field wound: "Interrupt turn" did not
cancel a turn. A halt was honored only at a seam (before a tool, or while
waiting on one), so a turn stuck in a model call or any other await kept
running and the button looked dead.

Now a halt is cooperative first; if the turn has not ended after a grace
period it is cancelled outright, the turn leaves the running set, and a
shell child it started is killed with its whole process tree.
"""
import asyncio
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import harness.agent as ag  # noqa: E402
from harness.tools import _run_shell  # noqa: E402
from tests.test_reins import _bare_agent  # noqa: E402


def _pull_reins_after(a, turn_id, delay):
    async def pull():
        await asyncio.sleep(delay)
        assert a.request_halt(turn_id)
    return pull()


def test_a_turn_that_ignores_the_halt_is_forced_after_the_grace(monkeypatch):
    monkeypatch.setenv("AEDELGARD_HALT_GRACE_S", "1")
    a = _bare_agent()

    async def stuck(user_message, channel_id, progress, turn_id, **kw):
        await asyncio.sleep(600)      # a model call that never comes back
        return "never"
    a._respond_inner = stuck

    async def scenario():
        t0 = time.monotonic()
        reply, _ = await asyncio.gather(
            ag.GaladrielAgent.respond(a, "hi", turn_id="tF"),
            _pull_reins_after(a, "tF", 0.3))
        return reply, time.monotonic() - t0

    reply, elapsed = asyncio.run(scenario())
    assert elapsed < 6, f"forced halt took {elapsed:.1f}s"
    assert "forced" in reply.lower()
    assert "tF" not in a._running_turns and "tF" not in a._halted_turns


def test_a_cooperative_halt_is_not_forced(monkeypatch):
    monkeypatch.setenv("AEDELGARD_HALT_GRACE_S", "5")
    a = _bare_agent()

    async def polite(user_message, channel_id, progress, turn_id, **kw):
        while not a._halted(turn_id):
            await asyncio.sleep(0.05)
        return "halted at a seam"
    a._respond_inner = polite

    async def scenario():
        reply, _ = await asyncio.gather(
            ag.GaladrielAgent.respond(a, "hi", turn_id="tC"),
            _pull_reins_after(a, "tC", 0.2))
        return reply

    assert asyncio.run(scenario()) == "halted at a seam"


def test_cancelling_a_shell_kills_its_tree():
    async def scenario():
        task = asyncio.ensure_future(_run_shell("sleep 3141 & sleep 3142"))
        await asyncio.sleep(1.0)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(scenario())
    time.sleep(0.3)
    survivors = subprocess.run(["pgrep", "-f", "sleep 314[12]"], capture_output=True).stdout
    assert not survivors, "a cancelled shell left its children running"
