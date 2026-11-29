"""Acceptance tests — the activity watchdog and honest provider failures.

Born 2026-10-20, from a pair of `[SYSTEM:DRONE_DONE]` turns that were killed at
exactly 600.0s of wall-clock even though every step inside them had completed on
schedule. The real cause was a **total-wall-clock guillotine** masquerading as a
watchdog: `_agent_deadline` wrapped the whole multi-step turn in a single
`asyncio.wait_for(..., 600)`, so fifteen healthy 40-second steps summed past the
ceiling and the turn was abandoned at the finish line — twice.

Three corrections, each pinned here:

1. **A watchdog, not a guillotine.** A scheduled turn is abandoned only when it
   makes *no progress* for `AEDELGARD_AGENT_TURN_IDLE` seconds (default 900 —
   comfortably above the 600s provider read timeout a single call may hold), or
   when it exceeds a generous absolute ceiling (default 1800). A turn that keeps
   emitting progress survives, however many steps it takes.
2. **402 is fallback-worthy.** HTTP 402 ("prepayment credits are depleted") is
   exactly the "provider unavailable — step down the ladder" case the fallback
   chain exists for. It was hard-raising instead.
3. **The failure notice stops lying.** An inbound turn that died on a billing
   error must not be reported to the human as "my brain timed out".
"""
from __future__ import annotations

import asyncio
import time

import pytest

from harness.providers import _is_fallback_worthy
from harness import scheduler


# ── 1. the watchdog ─────────────────────────────────────────────────────────


def test_turn_ceiling_default_is_generous():
    """The absolute ceiling must be well above a normal multi-step turn."""
    assert scheduler._AGENT_TURN_DEADLINE >= 1800, (
        "the scheduler ceiling must not guillotine a healthy multi-step turn")
    assert scheduler._AGENT_TURN_IDLE > 0


def test_activity_watchdog_survives_a_long_productive_turn():
    """A turn that keeps emitting progress is never guillotined on wall-clock.

    The coro runs far longer than the idle window AND than the ceiling would
    have allowed a legacy wait_for, but it beats every 20ms — a live turn.
    """
    async def _run():
        beats = {"t": time.monotonic()}

        async def beat(ev):
            # production emits `progress(event)` POSITIONALLY (agent._emit_progress);
            # this stub must accept that exact call shape.
            beats["t"] = time.monotonic()

        async def producer(progress=None):
            for _ in range(20):
                await asyncio.sleep(0.02)
                await _emit(progress)
            return "done"

        async def _emit(progress):
            if progress:
                r = progress({"type": "step"})
                if asyncio.iscoroutine(r):
                    await r

        return await scheduler._agent_deadline(
            producer(progress=beat), "productive turn",
            timeout=5, idle=0.15, activity=lambda: beats["t"])

    assert asyncio.run(_run()) == "done"


def test_activity_watchdog_abandons_a_stalled_turn():
    """No progress for the idle window → abandoned, and it must not block."""
    async def _run():
        beats = {"t": time.monotonic()}

        async def hang():
            await asyncio.sleep(3600)

        return await scheduler._agent_deadline(
            hang(), "stalled turn", timeout=30, idle=0.1,
            activity=lambda: beats["t"])

    assert asyncio.run(_run()) is None


def test_activity_watchdog_still_enforces_the_hard_ceiling():
    """A turn that beats forever but never finishes is still capped at last."""
    async def _run():
        beats = {"t": time.monotonic()}

        async def immortal():
            while True:
                beats["t"] = time.monotonic()
                await asyncio.sleep(0.01)

        return await scheduler._agent_deadline(
            immortal(), "immortal turn", timeout=0.2, idle=300,
            activity=lambda: beats["t"])

    assert asyncio.run(_run()) is None


def test_activity_watchdog_propagates_real_errors():
    """A genuine exception must surface, never be swallowed as a timeout."""
    async def _run():
        beats = {"t": time.monotonic()}

        async def boom():
            raise ValueError("real bug")

        return await scheduler._agent_deadline(
            boom(), "boom turn", timeout=5, activity=lambda: beats["t"])

    try:
        asyncio.run(_run())
    except ValueError as e:
        assert "real bug" in str(e)
    else:
        raise AssertionError("a genuine exception must propagate")


def test_scheduler_wires_activity_into_the_turn():
    """The watchdog is only real if the scheduler feeds it a progress clock."""
    src = (scheduler.__file__ and open(scheduler.__file__, encoding="utf-8").read()) or ""
    assert "activity=" in src, "the scheduler must pass an activity clock"
    assert "_AGENT_TURN_IDLE" in src, "the idle window must be configurable"


# ── 2. 402 is fallback-worthy ───────────────────────────────────────────────


class _FakeStatusError(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.status_code = status


def test_402_is_fallback_worthy():
    """A depleted key must step down the ladder, not hard-raise."""
    assert _is_fallback_worthy(_FakeStatusError(402))


def test_payment_status_family_is_fallback_worthy():
    for status in (402, 403, 429, 500, 503):
        assert _is_fallback_worthy(_FakeStatusError(status)), status


def test_a_bug_is_still_not_fallback_worthy():
    """402 must not have loosened the guard against masking our own bugs."""
    assert not _is_fallback_worthy(TypeError("our bug"))
    assert not _is_fallback_worthy(_FakeStatusError(401))


# ── 3. the honest failure notice ────────────────────────────────────────────


def test_billing_failure_is_not_reported_as_a_timeout():
    from harness import channel_owners

    exc = RuntimeError(
        'Gemini HTTP 402: {"error": {"code": 402, "message": '
        '"Your prepayment credits are depleted."}}')
    notice = channel_owners.failure_notice(exc)
    low = notice.lower()
    assert "timed out" not in low and "timeout" not in low, (
        "a billing error must not be reported as a timeout")
    assert "credit" in low or "quota" in low or "billing" in low


def test_a_real_timeout_still_reads_as_a_timeout():
    from harness import channel_owners

    notice = channel_owners.failure_notice(asyncio.TimeoutError())
    assert "timed out" in notice.lower() or "took too long" in notice.lower()


def test_unknown_failure_is_generic_but_honest():
    from harness import channel_owners

    notice = channel_owners.failure_notice(ValueError("something odd"))
    assert notice.strip()
    assert "timed out" not in notice.lower()
