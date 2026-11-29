"""The scheduled-turn deadline: a wedged provider call must never hold the mind.

Born 2026-09-22 — the body "lock-up" was a stalled provider response inside a
scheduled turn; with only the client's own timeout, the mind froze. `_agent_deadline`
is the belt-and-braces ceiling: a routine that exceeds it is abandoned, not awaited
forever.
"""

import asyncio

from harness.scheduler import _agent_deadline


def test_deadline_returns_result_when_fast():
    async def _run():
        async def fast():
            return "done"
        return await _agent_deadline(fast(), "fast turn", timeout=5)
    assert asyncio.run(_run()) == "done"


def test_deadline_abandons_hang_and_returns_none():
    async def _run():
        async def hang():
            await asyncio.sleep(3600)
        return await _agent_deadline(hang(), "hung turn", timeout=0.05)
    # Must not raise and must not block: the stalled turn is dropped.
    assert asyncio.run(_run()) is None


def test_deadline_does_not_swallow_real_errors():
    async def _run():
        async def boom():
            raise ValueError("real bug")
        return await _agent_deadline(boom(), "boom turn", timeout=5)
    try:
        asyncio.run(_run())
    except ValueError as e:
        assert "real bug" in str(e)
    else:
        raise AssertionError("a genuine exception must propagate, not be hidden")
