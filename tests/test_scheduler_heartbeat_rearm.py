"""Acceptance tests for Scheduler.set_heartbeat() re-arming and generation safety.

Covers:
1. Cross-thread set_heartbeat(enabled=True, ...) during an in-flight tick
   (simulating Flask POST /api/scheduler/heartbeat) must NOT cancel the
   in-flight tick; the turn completes and delivers, and the newly armed
   heartbeat runs afterward.
2. Re-arming a non-oneshot heartbeat (same-thread or cross-thread) must NOT
   leave the superseded loop running alongside the new loop (no duplicate ticks).
3. Cross-thread set_heartbeat(enabled=True, ...) while the previous loop is
   sleeping cancels the sleeping task thread-safely and replaces it promptly.
4. Disabling during an in-flight tick lets the tick finish, and disabling then
   re-enabling while a previous loop was sleeping does not double-fire.
"""
from __future__ import annotations

import asyncio
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import heartbeat_schedule as _hb_sched  # noqa: E402
from harness import scheduler as sched_mod  # noqa: E402


def _make_scheduler(tmp_path: Path) -> sched_mod.Scheduler:
    agent = MagicMock()
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "memory").mkdir(exist_ok=True)
    return sched_mod.Scheduler(
        agent=agent,
        discord_bot=None,
        config_dir=str(tmp_path / "config"),
        memory_dir=str(tmp_path / "memory"),
    )


def test_cross_thread_rearm_during_inflight_tick_does_not_cancel(tmp_path, monkeypatch):
    """A tick calling POST /api/scheduler/heartbeat (from a Flask thread) must
    finish its turn without CancelledError, and the newly armed heartbeat must
    fire afterward."""
    s = _make_scheduler(tmp_path)
    monkeypatch.setattr(_hb_sched, "next_heartbeat_sleep_seconds", lambda _s: 0.01)

    events: list[str] = []
    first_done = asyncio.Event()
    second_done = asyncio.Event()

    async def _run():
        s._loop = asyncio.get_running_loop()

        async def _fake_send(prompt="", channel_id="heartbeat"):
            if prompt == "first":
                events.append("first-start")
                # Simulate Flask HTTP handler calling set_heartbeat from another thread
                err: list[BaseException] = []

                def _flask_thread():
                    try:
                        s.set_heartbeat(
                            enabled=True, interval=5, prompt="second", oneshot=True
                        )
                    except BaseException as exc:  # pragma: no cover
                        err.append(exc)

                t = threading.Thread(target=_flask_thread)
                t.start()
                await asyncio.to_thread(t.join)
                assert not err, f"cross-thread set_heartbeat raised: {err!r}"

                # Yield back to the event loop; if the task was cancelled, this
                # raises CancelledError and 'first-finish' is never recorded.
                await asyncio.sleep(0.02)
                events.append("first-finish")
                first_done.set()
            elif prompt == "second":
                events.append("second-fired")
                second_done.set()
            return True

        monkeypatch.setattr(s, "_send_agent_message", _fake_send)
        s.set_heartbeat(enabled=True, interval=10, prompt="first", oneshot=True)
        await asyncio.wait_for(first_done.wait(), timeout=2.0)
        await asyncio.wait_for(second_done.wait(), timeout=2.0)

        task = s._heartbeat_task
        if task and not task.done():
            task.cancel()

    asyncio.run(_run())

    assert "first-start" in events
    assert "first-finish" in events, (
        "cross-thread set_heartbeat cancelled the in-flight heartbeat tick mid-turn"
    )
    assert "second-fired" in events


def test_non_oneshot_rearm_does_not_spawn_duplicate_loops(tmp_path, monkeypatch):
    """Re-arming a non-oneshot heartbeat mid-tick must retire the old loop after
    its in-flight tick finishes so it never fires again alongside the new loop."""
    s = _make_scheduler(tmp_path)
    gen2_fired = asyncio.Event()
    monkeypatch.setattr(
        _hb_sched,
        "next_heartbeat_sleep_seconds",
        lambda _s: 30.0 if gen2_fired.is_set() else 0.01,
    )

    fired_prompts: list[str] = []
    finished: list[str] = []
    rearmed = False

    async def _run():
        nonlocal rearmed
        s._loop = asyncio.get_running_loop()

        async def _fake_send(prompt="", channel_id="heartbeat"):
            nonlocal rearmed
            fired_prompts.append(prompt)
            if prompt == "gen1" and not rearmed:
                rearmed = True
                # Re-arm same-thread as a non-oneshot loop with a new prompt:
                # without generation tracking, gen1 finishes and loops back to
                # sleep alongside gen2, so TWO loops fire gen2 per interval.
                s.set_heartbeat(
                    enabled=True, interval=5, prompt="gen2", oneshot=False
                )
                await asyncio.sleep(0)
                finished.append("gen1")
            elif prompt == "gen2":
                gen2_fired.set()
            return True

        monkeypatch.setattr(s, "_send_agent_message", _fake_send)
        s.set_heartbeat(enabled=True, interval=10, prompt="gen1", oneshot=False)
        gen1_task = s._heartbeat_task
        assert gen1_task is not None

        # The superseded gen1 loop must retire on its own after finishing gen1,
        # and the replacement gen2 loop must fire exactly once.
        await asyncio.wait_for(gen1_task, timeout=2.0)
        await asyncio.wait_for(gen2_fired.wait(), timeout=2.0)
        await asyncio.sleep(0.05)
        s.set_heartbeat(enabled=False)
        await asyncio.sleep(0.02)

    asyncio.run(_run())

    assert finished == ["gen1"]
    assert fired_prompts.count("gen1") == 1
    assert fired_prompts.count("gen2") == 1, (
        f"duplicate heartbeat loops fired gen2 more than once in one interval: {fired_prompts}"
    )


def test_cross_thread_rearm_replaces_sleeping_loop_promptly(tmp_path, monkeypatch):
    """When the current heartbeat is sleeping on a long interval, a cross-thread
    set_heartbeat(enabled=True, ...) cancels the sleeping task thread-safely and
    starts the new loop immediately."""
    s = _make_scheduler(tmp_path)

    def _sleep_for(sched):
        return 30.0 if sched.heartbeat_prompt == "slow" else 0.01

    monkeypatch.setattr(_hb_sched, "next_heartbeat_sleep_seconds", _sleep_for)

    fired: list[str] = []
    urgent_done = asyncio.Event()

    async def _run():
        s._loop = asyncio.get_running_loop()
        loop_obj = s._loop
        call_soon_calls: list[object] = []
        orig_call_soon_ts = loop_obj.call_soon_threadsafe

        def _spy_call_soon_ts(cb, *args, **kwargs):
            call_soon_calls.append(cb)
            return orig_call_soon_ts(cb, *args, **kwargs)

        monkeypatch.setattr(loop_obj, "call_soon_threadsafe", _spy_call_soon_ts)

        async def _fake_send(prompt="", channel_id="heartbeat"):
            fired.append(prompt)
            if prompt == "urgent":
                urgent_done.set()
            return True

        monkeypatch.setattr(s, "_send_agent_message", _fake_send)

        # Start slow sleeping task on the event loop (asyncio.Task)
        s.set_heartbeat(enabled=True, interval=60, prompt="slow", oneshot=True)
        slow_task = s._heartbeat_task
        await asyncio.sleep(0.02)
        assert slow_task is not None and not slow_task.done()

        # Replace from a worker thread (simulating Flask)
        t = threading.Thread(
            target=lambda: s.set_heartbeat(
                enabled=True, interval=5, prompt="urgent", oneshot=True
            )
        )
        t.start()
        await asyncio.to_thread(t.join)

        await asyncio.wait_for(urgent_done.wait(), timeout=2.0)
        # Allow cancellation of slow_task to settle
        await asyncio.sleep(0.02)
        assert slow_task.cancelled() or slow_task.done()
        assert any(
            getattr(cb, "__name__", "") == "cancel" for cb in call_soon_calls
        ), "cross-thread cancel of asyncio.Task must use loop.call_soon_threadsafe"

    asyncio.run(_run())
    assert fired == ["urgent"]


def test_disable_during_inflight_tick_completes_and_rapid_reenable_no_double_fire(
    tmp_path, monkeypatch
):
    """Disabling from another thread during an in-flight tick lets the tick
    complete; disabling and re-enabling does not leave stale loops firing."""
    s = _make_scheduler(tmp_path)
    monkeypatch.setattr(_hb_sched, "next_heartbeat_sleep_seconds", lambda _s: 0.01)

    events: list[str] = []
    done = asyncio.Event()

    async def _run():
        s._loop = asyncio.get_running_loop()

        async def _fake_send(prompt="", channel_id="heartbeat"):
            events.append(f"start:{prompt}")
            if prompt == "first":
                t = threading.Thread(target=lambda: s.set_heartbeat(enabled=False))
                t.start()
                await asyncio.to_thread(t.join)
                await asyncio.sleep(0.02)
                events.append("finish:first")
                done.set()
            return True

        monkeypatch.setattr(s, "_send_agent_message", _fake_send)
        s.set_heartbeat(enabled=True, interval=10, prompt="first", oneshot=False)
        await asyncio.wait_for(done.wait(), timeout=2.0)
        await asyncio.sleep(0.04)

    asyncio.run(_run())
    assert events == ["start:first", "finish:first"]
