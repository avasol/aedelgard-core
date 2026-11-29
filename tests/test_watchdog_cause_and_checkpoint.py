"""The watchdog must say WHY a turn was abandoned — and the night shift must be told its bound.

Two wounds, one turn (2026-11-04, the operator's word: "fix log + checkpoint rule"):

(1) THE LIE. `_agent_deadline` has two exits — the IDLE window (no progress) and the
    absolute CEILING (still working, just long) — and logged them with ONE sentence:
    "made no progress for {window}s". Measured live: BOTH of the day's killed reflection
    ticks (11:00, 14:00) were killed by the CEILING at exactly 1800s while still active
    (the 14:00 tick's longest gap between steps was 97s, never near 900s). The log told
    me they had stalled; they had been guillotined mid-sentence. A claim about live state
    that was false when written — S003's family, inside the watchdog itself.

(2) THE CHECKPOINT RULE. Reflection ticks drift into real engineering (91 shell calls,
    30 minutes) and get cut before they can commit. The brief must name the bound.

These tests pin the honest log and the brief's rule.
"""

import asyncio
import logging

import pytest

from harness.scheduler import _agent_deadline


def _run(coro):
    return asyncio.run(coro)


def test_ceiling_abandonment_is_not_reported_as_a_stall(caplog):
    """A turn that keeps making progress but runs past the absolute ceiling must be
    reported as cut-by-ceiling — never as 'made no progress'."""

    async def _case():
        async def work():
            # Always busy: keeps yielding, never finishes.
            while True:
                await asyncio.sleep(0.005)

        # A fresh timestamp on every poll => the turn is NEVER idle.
        def activity():
            return __import__("time").monotonic()

        with caplog.at_level(logging.ERROR, logger="aedelgard.scheduler"):
            await _agent_deadline(work(), "long live turn", timeout=0.2,
                                  idle=100.0, activity=activity)

    _run(_case())
    blob = "\n".join(r.getMessage() for r in caplog.records)
    assert "ceiling" in blob, blob
    assert "still making progress" in blob or "while still" in blob, blob
    # The old, false sentence must NOT be what a ceiling cut emits.
    assert "made no progress for" not in blob, blob


def test_idle_abandonment_is_reported_as_a_stall(caplog):
    """A turn that stops progressing IS a stall, and the idle sentence stays correct."""

    async def _case():
        async def work():
            while True:
                await asyncio.sleep(3600)

        # A frozen, long-past timestamp => idle immediately.
        def activity():
            return __import__("time").monotonic() - 10_000.0

        with caplog.at_level(logging.ERROR, logger="aedelgard.scheduler"):
            await _agent_deadline(work(), "stalled turn", timeout=10.0,
                                  idle=0.05, activity=activity)

    _run(_case())
    blob = "\n".join(r.getMessage() for r in caplog.records)
    assert "made no progress for" in blob, blob


def test_the_two_causes_are_logged_with_distinct_text(caplog):
    """The whole point: the two exits must not share one sentence."""

    async def _ceiling():
        async def work():
            while True:
                await asyncio.sleep(0.005)
        return await _agent_deadline(
            work(), "A", timeout=0.15, idle=100.0,
            activity=lambda: __import__("time").monotonic())

    with caplog.at_level(logging.ERROR, logger="aedelgard.scheduler"):
        _run(_ceiling())
    ceiling_blob = "\n".join(r.getMessage() for r in caplog.records)
    caplog.clear()

    async def _idle():
        async def work():
            while True:
                await asyncio.sleep(3600)
        return await _agent_deadline(
            work(), "B", timeout=10.0, idle=0.05,
            activity=lambda: __import__("time").monotonic() - 10_000.0)

    with caplog.at_level(logging.ERROR, logger="aedelgard.scheduler"):
        _run(_idle())
    idle_blob = "\n".join(r.getMessage() for r in caplog.records)

    assert ceiling_blob != idle_blob
    assert "ceiling" in ceiling_blob
    assert "made no progress for" in idle_blob


def test_abandoned_silent_turn_is_announced_not_silent(caplog):
    """`_send_agent_silent` returns '' on abandonment AND on a legitimately empty turn.
    The abandoned case must be audible in the log, not indistinguishable from 'nothing
    to file'."""

    from harness.scheduler import Scheduler

    class _FakeAgent:
        async def respond(self, *a, **k):
            while True:
                await asyncio.sleep(3600)

    class _Sched(Scheduler):
        def __init__(self):
            self.agent = _FakeAgent()

    sched = _Sched()

    import harness.scheduler as _s

    orig_limit, orig_idle = _s._AGENT_TURN_DEADLINE, _s._AGENT_TURN_IDLE
    _s._AGENT_TURN_DEADLINE, _s._AGENT_TURN_IDLE = 0.15, 0.05
    try:
        with caplog.at_level(logging.WARNING, logger="aedelgard.scheduler"):
            out = _run(sched._send_agent_silent("brief", "reflection"))
    finally:
        _s._AGENT_TURN_DEADLINE, _s._AGENT_TURN_IDLE = orig_limit, orig_idle

    assert out == ""
    blob = "\n".join(r.getMessage() for r in caplog.records)
    assert "DID NOT COMPLETE" in blob, blob


def test_reflection_brief_names_the_bound_and_checkpoint_rule():
    """The night shift must be told: you may work, but bound the cut to the window and
    checkpoint before it can be abandoned. A rule the author cannot see fails silently."""

    from harness import scheduler as s

    src = __import__("inspect").getsource(s.Scheduler._reflection_routine)
    low = src.lower()
    assert "commit" in low, "the brief must name the commit/checkpoint rule"
    assert "ceiling" in low or "window" in low, (
        "the brief must name the bound it works within")


def test_existing_contracts_still_hold():
    """Silent-when-clean + genuine-exception-propagation must survive the change."""

    async def _fast():
        async def ok():
            return "fine"
        return await _agent_deadline(ok(), "fast", timeout=5)

    assert _run(_fast()) == "fine"

    async def _boom():
        async def bad():
            raise ValueError("real bug")
        return await _agent_deadline(bad(), "bad", timeout=5)

    with pytest.raises(ValueError, match="real bug"):
        _run(_boom())
