"""Nine Invariants Wave 3 — Scheduler reliability acceptance tests (B3, D4, F12, F13).

Covers:
  B3:  pending_wake compare-and-clear (preserve mid-turn re-arm) + actual hub
       delivery status check before clearing.
  D4:  _cron_loop DST-safe UTC sleep deltas + in-loop exception resilience.
  F12: configure_heartbeat called from inside an in-flight heartbeat tick must
       not cancel asyncio.current_task().
  F13: unreadable/corrupt drone marker quarantined to bad/ must not pin global
       assignments.next_action() state to "interrupted".
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

import pytest


# ── B3: pending_wake compare-and-clear + delivery receipt check ─────────────

def test_b3_wake_loop_preserves_mid_turn_rearmed_wake(tmp_path, monkeypatch):
    """If a new pending_wake is armed while the current wake turn is running,
    completing the old turn must NOT clear the newly armed prompt."""
    from harness import scheduler as sched_mod

    monkeypatch.setattr(sched_mod, "WAKE_GRACE_SECONDS", 0)

    class _Hub:
        async def deliver_receipt(self, message, event=None, **kw):
            return {
                "local_recorded": True,
                "external_delivered": ["discord"],
                "external_target": "discord",
                "external_status": "delivered",
            }

    class _Agent:
        model = "test-model"

        async def respond(self, prompt, **kw):
            return "old wake done"

    s = sched_mod.Scheduler(
        agent=_Agent(),
        hub=_Hub(),
        config_dir=str(tmp_path), memory_dir=str(tmp_path),
    )
    s.pending_wake = "[SYSTEM:WAKE:OLD] first"

    async def _fake_send(prompt, channel_id="wake"):
        # Simulate the agent arming a brand-new wake mid-turn.
        s.pending_wake = "[SYSTEM:WAKE:NEW] second"
        return True

    monkeypatch.setattr(s, "_send_agent_message", _fake_send)

    asyncio.run(s._wake_loop())

    assert s.pending_wake == "[SYSTEM:WAKE:NEW] second"


def test_b3_wake_loop_keeps_wake_armed_when_delivery_fails(tmp_path, monkeypatch):
    """When hub.deliver_receipt reports external_status == 'failed',
    _send_agent_message returns False and _wake_loop leaves pending_wake armed."""
    from harness import scheduler as sched_mod

    monkeypatch.setattr(sched_mod, "WAKE_GRACE_SECONDS", 0)

    class _FailingHub:
        async def deliver_receipt(self, message, event=None, **kw):
            return {
                "local_recorded": True,
                "external_delivered": [],
                "external_target": "discord",
                "external_status": "failed",
            }

        async def deliver(self, message, event=None, **kw):
            return []

    class _Agent:
        model = "test-model"

        async def respond(self, prompt, **kw):
            return "important wake report"

    s = sched_mod.Scheduler(
        agent=_Agent(),
        hub=_FailingHub(),
        config_dir=str(tmp_path), memory_dir=str(tmp_path),
    )
    s.pending_wake = "[SYSTEM:WAKE:RETRY] must not be lost"

    asyncio.run(s._wake_loop())

    assert s.pending_wake == "[SYSTEM:WAKE:RETRY] must not be lost"


# ── D4: DST-safe UTC sleep deltas + resilient cron loop ─────────────────────

def test_d4_cron_loop_dst_safe_utc_sleep_delta(tmp_path, monkeypatch):
    """Across CET->CEST spring-forward (2026-03-29 01:30+01:00 -> 03:30+02:00),
    real elapsed time is 3600s, not 7200s wall-clock."""
    from harness import scheduler as sched_mod

    cet = ZoneInfo("Europe/Stockholm")
    # 2026-03-29 01:30 CET (+01:00); clocks spring forward at 02:00 -> 03:00 (+02:00).
    # Target 03:30 CEST (+02:00) is 1 real hour (3600s) away, not 2 wall-clock hours.
    fake_now = datetime(2026, 3, 29, 1, 30, 0, tzinfo=cet)

    class _FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake_now if tz is not None else fake_now.replace(tzinfo=None)

    monkeypatch.setattr(sched_mod, "datetime", _FakeDateTime)

    slept = []

    async def _fake_sleep(secs):
        slept.append(secs)
        raise asyncio.CancelledError()

    monkeypatch.setattr(asyncio, "sleep", _fake_sleep)

    s = sched_mod.Scheduler(agent=object(), hub=object(), config_dir=str(tmp_path), memory_dir=str(tmp_path))
    s._last_dst_test = None

    async def _cb():
        pass

    asyncio.run(s._cron_loop("dst_test", time(3, 30), _cb, workday_only=False))

    assert slept, "expected _cron_loop to sleep until target_time"
    assert abs(slept[0] - 3600.0) < 1.0, f"expected 3600s across spring-forward, got {slept[0]}"


def test_d4_cron_loop_survives_callback_exception(tmp_path, monkeypatch):
    """An unexpected exception inside _cron_loop must log and continue looping
    rather than permanently killing the cron task until restart."""
    from harness import scheduler as sched_mod

    cet = ZoneInfo("Europe/Stockholm")
    # 1 minute after target (within 5-min grace period) so callback fires immediately.
    fake_now = datetime(2026, 6, 10, 8, 1, 0, tzinfo=cet)

    class _FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake_now if tz is not None else fake_now.replace(tzinfo=None)

    monkeypatch.setattr(sched_mod, "datetime", _FakeDateTime)

    calls = {"cb": 0, "sleeps": 0}

    async def _boom_then_ok():
        calls["cb"] += 1
        if calls["cb"] == 1:
            raise RuntimeError("transient cron failure")

    async def _fake_sleep(secs):
        calls["sleeps"] += 1
        if calls["sleeps"] >= 2:
            raise asyncio.CancelledError()

    monkeypatch.setattr(asyncio, "sleep", _fake_sleep)

    s = sched_mod.Scheduler(agent=object(), hub=object(), config_dir=str(tmp_path), memory_dir=str(tmp_path))
    s._last_resilience = None

    asyncio.run(s._cron_loop("resilience", time(8, 0), _boom_then_ok, workday_only=False))

    assert calls["cb"] == 1
    assert calls["sleeps"] >= 2, "cron loop exited on first exception instead of continuing"


# ── F12: self-cancelling heartbeat re-arm ───────────────────────────────────

def test_f12_configure_heartbeat_from_inside_tick_does_not_self_cancel(tmp_path, monkeypatch):
    """Re-arming heartbeat via configure_heartbeat(enabled=True, ...) from inside
    an in-flight heartbeat tick must NOT cancel the running tick task."""
    from harness import scheduler as sched_mod
    from harness import heartbeat_schedule as hb_sched

    monkeypatch.setattr(hb_sched, "next_heartbeat_sleep_seconds", lambda _s: 0.0)

    s = sched_mod.Scheduler(agent=object(), hub=object(), config_dir=str(tmp_path), memory_dir=str(tmp_path))
    events = []

    async def _run():
        s._loop = asyncio.get_running_loop()
        done_first = asyncio.Event()

        async def _fake_send(prompt, channel_id="heartbeat"):
            if prompt == "first":
                events.append("first-start")
                # Re-arm from inside the running heartbeat task itself!
                s.set_heartbeat(enabled=True, interval=15, prompt="second", oneshot=True)
                await asyncio.sleep(0)
                events.append("first-finish")
                done_first.set()
            elif prompt == "second":
                events.append("second-fired")
            return True

        monkeypatch.setattr(s, "_send_agent_message", _fake_send)
        s.set_heartbeat(enabled=True, interval=10, prompt="first", oneshot=True)
        await asyncio.wait_for(done_first.wait(), timeout=2.0)
        # Let the newly spawned task finish or cancel cleanly
        await asyncio.sleep(0.05)
        if s._heartbeat_task and not s._heartbeat_task.done():
            s._heartbeat_task.cancel()
            try:
                await s._heartbeat_task
            except asyncio.CancelledError:
                pass

    asyncio.run(_run())

    assert "first-start" in events
    assert "first-finish" in events, "in-flight heartbeat tick was cancelled mid-turn by self-re-arm"


# ── F13: unreadable drone marker must not pin global state to interrupted ───

def test_f13_unreadable_drone_marker_does_not_pin_next_action_interrupted(tmp_path, monkeypatch):
    """Quarantining a corrupt JSON marker in done/ to bad/ must not leave
    assignments.next_action() permanently pinned to state='interrupted'."""
    from harness import scheduler as sched_mod
    from harness import assignments, drone_service

    done_dir = tmp_path / "done"
    done_dir.mkdir()
    (done_dir / "corrupt_job_1.json").write_text("{not valid json", encoding="utf-8")

    task_root = tmp_path / "tasks"
    assignments.configure(None)
    assignments.configure(task_root)
    try:
        assignments.open("corrupt_job_1", "conv-1")
        monkeypatch.setattr(drone_service, "done_dir", lambda: str(done_dir))
        monkeypatch.setattr(drone_service, "sweep_lost_jobs", lambda: None)
        delivered = []
        monkeypatch.setattr(drone_service, "mark_delivered", lambda jid: delivered.append(jid))

        s = sched_mod.Scheduler(agent=object(), hub=object(), config_dir=str(tmp_path), memory_dir=str(tmp_path))
        asyncio.run(s._drone_bell_loop(first_delay=0.0, interval=0.0, max_ticks=1))

        assert (done_dir / "bad" / "corrupt_job_1.json").is_file()
        assert "corrupt_job_1" in delivered
        na = assignments.next_action()
        assert na["state"] != "interrupted", f"unreadable marker pinned next_action to interrupted: {na}"
    finally:
        assignments.configure(None)
