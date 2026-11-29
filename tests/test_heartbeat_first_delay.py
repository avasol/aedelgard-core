"""Acceptance tests for heartbeat `first_delay` and `oneshot` scheduling.

Covers:
  1. Pure validation helpers in ``harness.heartbeat_schedule`` (``parse_first_delay``
     and ``parse_heartbeat_request``).
  2. ``Scheduler.set_heartbeat(..., first_delay=..., oneshot=...)`` state,
     persistence round-trip, and ``get_status()`` (including ``__new__`` back-compat).
  3. ``Scheduler._heartbeat_loop()`` timing semantics:
     - ``first_delay`` sleeps once for ``first_delay * 60`` seconds, clears
       ``heartbeat_first_delay``, then falls back to ``interval * 60`` seconds.
     - ``oneshot=True`` disables and persists state *before* invoking
       ``_send_agent_message`` so it fires at most once, while still allowing
       the fired turn to re-arm a new heartbeat without being clobbered.
     - ``oneshot=True`` without ``first_delay`` uses ``interval * 60`` once.
  4. Tower ``POST /api/scheduler/heartbeat`` accepts ``first_delay`` and
     ``oneshot``, returns them in status JSON, and rejects invalid values
     with HTTP 400 without mutating scheduler state.
  5. Default skill ``config/default_skills/heartbeat-monitor.md`` documents
     version 1.2 Completion-First Sizing with ``first_delay`` and ``oneshot``.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_scheduler(tmp_path: Path):
    from harness.scheduler import Scheduler

    cfg = tmp_path / "config"
    mem = tmp_path / "memory"
    cfg.mkdir(exist_ok=True)
    mem.mkdir(exist_ok=True)
    agent = SimpleNamespace(journal=None)
    return Scheduler(agent=agent, config_dir=str(cfg), memory_dir=str(mem))


# ── 1. Validation helpers ────────────────────────────────────────────────────

def test_parse_first_delay_bounds_and_types():
    from harness.heartbeat_schedule import (
        MAX_FIRST_DELAY,
        MIN_FIRST_DELAY,
        parse_first_delay,
    )

    assert MIN_FIRST_DELAY == 1
    assert MAX_FIRST_DELAY == 240
    assert parse_first_delay(None) is None
    assert parse_first_delay(1) == 1
    assert parse_first_delay(18) == 18
    assert parse_first_delay("25") == 25
    assert parse_first_delay(240) == 240

    for bad in (0, -5, 241, 9999, True, False, 12.5, "abc", "", []):
        with pytest.raises(ValueError):
            parse_first_delay(bad)


def test_parse_heartbeat_request_valid_and_invalid():
    from harness.heartbeat_schedule import parse_heartbeat_request

    req = parse_heartbeat_request({
        "enabled": True,
        "interval": 5,
        "first_delay": 18,
        "oneshot": True,
        "prompt": "[SYSTEM:HEARTBEAT:RELEASE] check status",
    })
    assert req == {
        "enabled": True,
        "interval": 5,
        "prompt": "[SYSTEM:HEARTBEAT:RELEASE] check status",
        "first_delay": 18,
        "oneshot": True,
    }

    # Back-compat prompt alias & minimal disable payload
    req_min = parse_heartbeat_request({"enabled": False})
    assert req_min == {
        "enabled": False,
        "interval": None,
        "prompt": None,
        "first_delay": None,
        "oneshot": False,
    }
    req_alias = parse_heartbeat_request({
        "enabled": True,
        "heartbeat_prompt": "legacy prompt",
    })
    assert req_alias["prompt"] == "legacy prompt"

    with pytest.raises(ValueError, match="enabled"):
        parse_heartbeat_request({"interval": 10})
    with pytest.raises(ValueError):
        parse_heartbeat_request({"enabled": True, "first_delay": 0})
    with pytest.raises(ValueError):
        parse_heartbeat_request({"enabled": True, "first_delay": True})
    with pytest.raises(ValueError):
        parse_heartbeat_request({"enabled": True, "interval": "not-an-int"})
    with pytest.raises(ValueError):
        parse_heartbeat_request({"enabled": True, "oneshot": "yes"})


# ── 2. State, persistence & get_status ───────────────────────────────────────

def test_set_heartbeat_state_persistence_and_reset(tmp_path):
    from harness.scheduler import Scheduler

    s = _make_scheduler(tmp_path)
    s.set_heartbeat(
        enabled=True,
        interval=5,
        first_delay=18,
        oneshot=True,
        prompt="[SYSTEM:HEARTBEAT:GATE] watch gate",
    )
    st = s.get_status()
    assert st["heartbeat_enabled"] is True
    assert st["heartbeat_interval"] == 5
    assert st["heartbeat_first_delay"] == 18
    assert st["heartbeat_oneshot"] is True
    assert st["heartbeat_started_at"] is not None
    assert st["heartbeat_next_fire_at"] == pytest.approx(
        st["heartbeat_started_at"] + 18 * 60, abs=2.0
    )

    # Round-trip from scheduler_state.json
    reloaded = Scheduler(
        agent=SimpleNamespace(journal=None),
        config_dir=str(tmp_path / "config"),
        memory_dir=str(tmp_path / "memory"),
    )
    assert reloaded.heartbeat_enabled is True
    assert reloaded.heartbeat_interval == 5
    assert reloaded.heartbeat_first_delay == 18
    assert reloaded.heartbeat_oneshot is True
    assert reloaded.heartbeat_next_fire_at == pytest.approx(
        st["heartbeat_next_fire_at"], abs=0.01
    )

    # Disabling clears first_delay, oneshot, and next_fire_at
    reloaded.set_heartbeat(enabled=False)
    st_off = reloaded.get_status()
    assert st_off["heartbeat_enabled"] is False
    assert st_off["heartbeat_first_delay"] is None
    assert st_off["heartbeat_oneshot"] is False
    assert st_off["heartbeat_next_fire_at"] is None

    # Re-arming without first_delay/oneshot stays clean
    reloaded.set_heartbeat(enabled=True, interval=20)
    st_plain = reloaded.get_status()
    assert st_plain["heartbeat_interval"] == 20
    assert st_plain["heartbeat_first_delay"] is None
    assert st_plain["heartbeat_oneshot"] is False
    assert st_plain["heartbeat_next_fire_at"] == pytest.approx(
        st_plain["heartbeat_started_at"] + 20 * 60, abs=2.0
    )


def test_get_status_backcompat_with_uninitialized_scheduler():
    from harness.scheduler import Scheduler

    s = Scheduler.__new__(Scheduler)
    s.heartbeat_enabled = True
    s.heartbeat_interval = 20
    s.heartbeat_started_at = 0.0
    s.heartbeat_prompt = "[SYSTEM:HEARTBEAT:TEST] check"
    s.pending_wake = None

    st = s.get_status()
    assert st["heartbeat_first_delay"] is None
    assert st["heartbeat_oneshot"] is False
    assert st["heartbeat_next_fire_at"] is None


# ── 3. Async loop semantics ──────────────────────────────────────────────────

def test_heartbeat_loop_first_delay_then_interval_fallback(tmp_path, monkeypatch):
    s = _make_scheduler(tmp_path)
    sleeps: list[float] = []
    fired: list[str] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    async def fake_send(prompt, channel_id="heartbeat"):
        fired.append(prompt)
        # First fire should already have consumed heartbeat_first_delay
        assert s.heartbeat_first_delay is None
        if len(fired) >= 2:
            s.set_heartbeat(enabled=False)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(s, "_send_agent_message", fake_send)

    s.heartbeat_enabled = True
    s.heartbeat_interval = 5
    s.heartbeat_first_delay = 18
    s.heartbeat_oneshot = False
    s.heartbeat_prompt = "[SYSTEM:HEARTBEAT:BUILD] inspect log"

    asyncio.run(s._heartbeat_loop())

    assert sleeps == [18 * 60, 5 * 60]
    assert len(fired) == 2
    assert s.heartbeat_enabled is False
    assert s.heartbeat_first_delay is None


def test_heartbeat_loop_oneshot_auto_disables_before_turn_and_fires_once(
    tmp_path, monkeypatch
):
    s = _make_scheduler(tmp_path)
    sleeps: list[float] = []
    state_during_turn: dict = {}

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    async def fake_send(prompt, channel_id="heartbeat"):
        # Must already be disabled in memory and persisted on disk BEFORE the turn runs
        state_during_turn["enabled_mem"] = s.heartbeat_enabled
        state_during_turn["oneshot_mem"] = s.heartbeat_oneshot
        state_during_turn["first_delay_mem"] = s.heartbeat_first_delay
        saved = json.loads((tmp_path / "config" / "scheduler_state.json").read_text(encoding="utf-8"))
        state_during_turn["enabled_disk"] = saved["heartbeat_enabled"]

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(s, "_send_agent_message", fake_send)

    s.set_heartbeat(
        enabled=True,
        interval=10,
        first_delay=18,
        oneshot=True,
        prompt="[SYSTEM:HEARTBEAT:ONCE] single check",
    )
    asyncio.run(s._heartbeat_loop())

    assert sleeps == [18 * 60]
    assert state_during_turn == {
        "enabled_mem": False,
        "oneshot_mem": False,
        "first_delay_mem": None,
        "enabled_disk": False,
    }
    assert s.heartbeat_enabled is False


def test_heartbeat_loop_oneshot_without_first_delay_uses_interval(
    tmp_path, monkeypatch
):
    s = _make_scheduler(tmp_path)
    sleeps: list[float] = []
    fired = 0

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    async def fake_send(prompt, channel_id="heartbeat"):
        nonlocal fired
        fired += 1

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(s, "_send_agent_message", fake_send)

    s.set_heartbeat(enabled=True, interval=20, oneshot=True, prompt="once at 20m")
    asyncio.run(s._heartbeat_loop())

    assert sleeps == [20 * 60]
    assert fired == 1
    assert s.heartbeat_enabled is False


def test_heartbeat_loop_oneshot_allows_turn_to_rearm_without_clobber(
    tmp_path, monkeypatch
):
    s = _make_scheduler(tmp_path)
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    async def fake_send(prompt, channel_id="heartbeat"):
        # Simulate the agent noticing the job ran long and arming a 5m follow-up
        s.heartbeat_enabled = True
        s.heartbeat_interval = 5
        s.heartbeat_oneshot = False
        s.heartbeat_first_delay = None
        s._save_state()

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(s, "_send_agent_message", fake_send)

    s.set_heartbeat(enabled=True, interval=10, first_delay=18, oneshot=True, prompt="check")
    asyncio.run(s._heartbeat_loop())

    # Old oneshot loop exited after 1 fire AND did not clobber the re-armed state
    assert sleeps == [18 * 60]
    assert s.heartbeat_enabled is True
    assert s.heartbeat_interval == 5
    assert s.heartbeat_oneshot is False


# ── 4. Tower HTTP API (/api/scheduler/heartbeat) ─────────────────────────────

def test_tower_api_scheduler_heartbeat_first_delay_and_oneshot(tmp_path):
    from tower.app import create_tower

    s = _make_scheduler(tmp_path)
    app = create_tower(agent=None, scheduler=s)
    client = app.test_client()

    res = client.post(
        "/api/scheduler/heartbeat",
        json={
            "enabled": True,
            "first_delay": 18,
            "interval": 5,
            "oneshot": True,
            "prompt": "[SYSTEM:HEARTBEAT:GATE] check once",
        },
    )
    assert res.status_code == 200
    body = res.get_json()
    assert body["heartbeat_enabled"] is True
    assert body["heartbeat_first_delay"] == 18
    assert body["heartbeat_interval"] == 5
    assert body["heartbeat_oneshot"] is True
    assert body["heartbeat_next_fire_at"] is not None

    # Invalid first_delay must fail closed with 400 and leave current state intact
    for bad_payload in (
        {"enabled": True, "first_delay": 0},
        {"enabled": True, "first_delay": -3},
        {"enabled": True, "first_delay": 999},
        {"enabled": True, "first_delay": True},
        {"enabled": True, "first_delay": "nope"},
        {"enabled": True, "oneshot": "yes"},
        {"interval": 10},
    ):
        bad_res = client.post("/api/scheduler/heartbeat", json=bad_payload)
        assert bad_res.status_code == 400
        assert "error" in bad_res.get_json()

    # Previous armed state untouched by invalid requests
    assert s.heartbeat_enabled is True
    assert s.heartbeat_first_delay == 18
    assert s.heartbeat_oneshot is True

    # Disable cleanly
    off = client.post("/api/scheduler/heartbeat", json={"enabled": False})
    assert off.status_code == 200
    assert off.get_json()["heartbeat_enabled"] is False
    assert off.get_json()["heartbeat_first_delay"] is None
    assert off.get_json()["heartbeat_oneshot"] is False


# ── 5. Default skill v1.2 ────────────────────────────────────────────────────

def test_default_heartbeat_monitor_skill_documents_completion_first_sizing():
    skill_path = REPO_ROOT / "config" / "default_skills" / "heartbeat-monitor.md"
    text = skill_path.read_text(encoding="utf-8")
    assert "version: 1.2" in text
    assert "first_delay" in text
    assert "oneshot" in text
    assert "Completion-First Sizing" in text
