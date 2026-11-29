"""Acceptance tests for scheduler post-sleep grace check and goodnight heartbeat survival.

Verifies:
1. _cron_loop enforces the 300s grace window AFTER asyncio.sleep wakes (e.g. after
   modern standby / hibernation), skipping missed routines instead of firing hours late.
2. When skipping a post-sleep miss that crossed midnight, _cron_loop stamps the
   target's date (not the wake day's date) so the new day's routine is not suppressed.
3. _goodnight_routine preserves a running heartbeat by default (end_at_goodnight=False)
   and does not claim the heartbeat will be disabled.
4. _goodnight_routine disables a heartbeat explicitly marked end_at_goodnight=True and
   names its topic/prompt in the goodnight message.
5. Explicit Scheduler.rest() still disables any running heartbeat.
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, time, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import scheduler as sched_mod  # noqa: E402


def _make_scheduler(tmp_path: Path) -> sched_mod.Scheduler:
    agent = MagicMock()
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "memory").mkdir(exist_ok=True)
    sched = sched_mod.Scheduler(
        agent=agent,
        discord_bot=None,
        config_dir=str(tmp_path / "config"),
        memory_dir=str(tmp_path / "memory"),
    )
    return sched


def test_cron_loop_skips_when_waking_hours_late_after_sleep(tmp_path, monkeypatch):
    """Sleeping through 21:00 CET and waking at 09:39 CET next day must NOT fire."""
    sched = _make_scheduler(tmp_path)
    called = []

    async def cb():
        called.append(True)

    # First datetime.now(CET): Friday 2026-11-27 19:43:48 CET (before 21:00 target).
    # After sleep (modern standby): Saturday 2026-11-28 09:39:17 CET (12h 39m late).
    clock = [
        datetime(2026, 11, 27, 19, 43, 48, tzinfo=sched_mod.CET),
        datetime(2026, 11, 28, 9, 39, 17, tzinfo=sched_mod.CET),
        datetime(2026, 11, 28, 9, 39, 18, tzinfo=sched_mod.CET),
    ]
    idx = {"i": 0}

    class _FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            val = clock[min(idx["i"], len(clock) - 1)]
            return val if tz is None else val.astimezone(tz)

    sleeps = []

    async def fake_sleep(secs):
        sleeps.append(secs)
        idx["i"] += 1
        if len(sleeps) >= 2:
            raise asyncio.CancelledError()

    monkeypatch.setattr(sched_mod, "datetime", _FakeDateTime)
    monkeypatch.setattr(sched_mod.asyncio, "sleep", fake_sleep)

    asyncio.run(sched._cron_loop("goodnight", time(21, 0), cb, workday_only=False))

    assert called == [], "Routine must NOT fire when waking 12+ hours past target"
    assert sched._last_goodnight == "2026-11-27", (
        "Skipped post-sleep miss must stamp the target's date (2026-11-27), "
        "not the wake day (2026-11-28), so Saturday's routine is not suppressed"
    )


def test_cron_loop_fires_normally_within_grace_after_sleep(tmp_path, monkeypatch):
    """Normal wake 5 seconds after target_time fires the callback once."""
    sched = _make_scheduler(tmp_path)
    called = []

    async def cb():
        called.append(True)

    clock = [
        datetime(2026, 11, 27, 20, 55, 0, tzinfo=sched_mod.CET),
        datetime(2026, 11, 27, 21, 0, 5, tzinfo=sched_mod.CET),
        datetime(2026, 11, 27, 21, 0, 6, tzinfo=sched_mod.CET),
    ]
    idx = {"i": 0}

    class _FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            val = clock[min(idx["i"], len(clock) - 1)]
            return val if tz is None else val.astimezone(tz)

    sleeps = []

    async def fake_sleep(secs):
        sleeps.append(secs)
        idx["i"] += 1
        if len(sleeps) >= 2:
            raise asyncio.CancelledError()

    monkeypatch.setattr(sched_mod, "datetime", _FakeDateTime)
    monkeypatch.setattr(sched_mod.asyncio, "sleep", fake_sleep)

    asyncio.run(sched._cron_loop("goodnight", time(21, 0), cb, workday_only=False))

    assert len(called) == 1
    assert sched._last_goodnight == "2026-11-27"


def test_goodnight_preserves_running_heartbeat_by_default(tmp_path, monkeypatch):
    """Standing heartbeats survive goodnight unless marked end_at_goodnight=True."""
    sched = _make_scheduler(tmp_path)
    sched.heartbeat_enabled = True
    sched.heartbeat_prompt = "[WATCH-TASK] monitor standing queue"

    sent_prompts = []

    async def fake_send(prompt, channel_id="goodnight"):
        sent_prompts.append(prompt)

    monkeypatch.setattr(sched, "_send_agent_message", fake_send)
    monkeypatch.setattr(sched, "_backup_note", lambda: "")
    monkeypatch.setattr(sched_mod.reaper, "schedule", lambda *_a, **_kw: None)

    async def _run():
        await sched._goodnight_routine()

    asyncio.run(_run())

    assert sched.heartbeat_enabled is True, "Goodnight must not kill a default standing heartbeat"
    assert len(sent_prompts) == 1
    assert "disabled until morning" not in sent_prompts[0].lower()


def test_goodnight_stops_heartbeat_when_end_at_goodnight_is_true_and_names_it(tmp_path, monkeypatch):
    """A heartbeat opted into end_at_goodnight=True IS stopped at goodnight and named."""
    sched = _make_scheduler(tmp_path)
    sent_prompts = []

    async def fake_send(prompt, channel_id="goodnight"):
        sent_prompts.append(prompt)

    monkeypatch.setattr(sched, "_send_agent_message", fake_send)
    monkeypatch.setattr(sched, "_backup_note", lambda: "")
    monkeypatch.setattr(sched_mod.reaper, "schedule", lambda *_a, **_kw: None)

    async def _run():
        sched._loop = asyncio.get_running_loop()
        sched.set_heartbeat(
            enabled=True,
            interval=10,
            prompt="WATCH-TASK nightly sweep",
            end_at_goodnight=True,
        )
        assert sched.heartbeat_enabled is True
        await sched._goodnight_routine()
        # Clean up any background heartbeat task if spawned
        if sched._heartbeat_task and not sched._heartbeat_task.done():
            sched._heartbeat_task.cancel()
            try:
                await sched._heartbeat_task
            except asyncio.CancelledError:
                pass

    asyncio.run(_run())

    assert sched.heartbeat_enabled is False
    assert len(sent_prompts) == 1
    assert "WATCH-TASK" in sent_prompts[0]


def test_explicit_rest_still_disables_heartbeat(tmp_path):
    """Verbal/explicit REST still disables any running heartbeat regardless of end_at_goodnight."""
    sched = _make_scheduler(tmp_path)
    sched.heartbeat_enabled = True
    sched.heartbeat_end_at_goodnight = False
    sched.rest()
    assert sched.heartbeat_enabled is False
