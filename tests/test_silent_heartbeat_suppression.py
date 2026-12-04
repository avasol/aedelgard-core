"""Regression tests for non-Claude silent heartbeat suppression in scheduler.py.

Non-Claude models that refuse to emit 0 visible tokens after thinking emit
sentinel strings (`[SILENT]`, `HEARTBEAT_OK`) or bare suppression artifacts
(`No content.`, `抑制 No content.`, `Testing? No, empty! 抑制 No content.`).
Those must be treated as silent ticks (logged, not delivered).
"""

from __future__ import annotations

import asyncio
import pytest

from harness.scheduler import DEFAULT_HEARTBEAT_PROMPT, Scheduler


class _StubAgent:
    def __init__(self, reply: str):
        self._reply = reply

    async def respond(self, prompt, channel_id=None, progress=None, origin=None):
        return self._reply


def _make_scheduler(reply: str, tmp_path):
    delivered = []
    sched = Scheduler(
        _StubAgent(reply),
        config_dir=str(tmp_path / "config"),
        memory_dir=str(tmp_path / "memory"),
    )

    async def _fake_deliver(msg, channel_id=None, **kw):
        delivered.append((channel_id, msg))
        return True

    sched._deliver = _fake_deliver
    return sched, delivered


@pytest.mark.parametrize("reply", [
    "",
    "   ",
    "[SILENT]",
    " [silent] ",
    "HEARTBEAT_OK",
    "No content.",
    "no content",
    "抑制 No content.",
    "Testing? No, empty! 抑制 No content.",
])
def test_silent_heartbeat_replies_are_not_delivered(reply, tmp_path):
    sched, delivered = _make_scheduler(reply, tmp_path)
    ok = asyncio.run(sched._send_agent_message("[SYSTEM:HEARTBEAT] check", channel_id="heartbeat"))
    assert ok is True
    assert delivered == []


def test_real_heartbeat_update_is_still_delivered(tmp_path):
    sched, delivered = _make_scheduler("Pipeline finished: 240/240 scored.", tmp_path)
    ok = asyncio.run(sched._send_agent_message("[SYSTEM:HEARTBEAT] check", channel_id="heartbeat"))
    assert ok is True
    assert delivered == [("heartbeat", "Pipeline finished: 240/240 scored.")]


def test_explicit_silent_sentinel_suppressed_on_other_scheduled_channels(tmp_path):
    sched, delivered = _make_scheduler("[SILENT]", tmp_path)
    ok = asyncio.run(sched._send_agent_message("[SYSTEM:MORNING] check", channel_id="morning"))
    assert ok is True
    assert delivered == []


def test_default_heartbeat_prompt_documents_silent_sentinel():
    assert "[SILENT]" in DEFAULT_HEARTBEAT_PROMPT
