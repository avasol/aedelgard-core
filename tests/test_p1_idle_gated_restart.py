"""P1 acceptance tests — idle-gated tray restart in packaging/common/body_launch.py.

Verifies that tray-initiated restarts and update restarts wait for active
turns and running drones to finish before relaunching, with a human override,
unreachable-body escape hatch, and finite cap.
"""

from __future__ import annotations

import importlib.util
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BODY_LAUNCH_PATH = REPO / "packaging" / "common" / "body_launch.py"
BODY_LAUNCH_SRC = BODY_LAUNCH_PATH.read_text(encoding="utf-8")


def _load_body_launch():
    spec = importlib.util.spec_from_file_location("body_launch_p1", BODY_LAUNCH_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


body_launch = _load_body_launch()


def _make_fake_clock(step_s: float = 5.0):
    now = [0.0]

    def clock() -> float:
        return now[0]

    def sleep(dt: float) -> None:
        now[0] += dt

    return clock, sleep, now


def test_p1_brain_busy_waits_for_two_consecutive_idle_polls():
    """brain_busy=True waits until two consecutive polls report idle."""
    polls = iter([
        {"brain_busy": True, "drone_running": 0, "heartbeat": {"enabled": True}},
        {"brain_busy": True, "drone_running": 0, "heartbeat": {"enabled": True}},
        {"brain_busy": False, "drone_running": 0, "heartbeat": {"enabled": True}},
        {"brain_busy": False, "drone_running": 0, "heartbeat": {"enabled": True}},
    ])
    notes: list[str] = []
    clock, sleep, _ = _make_fake_clock()

    result = body_launch._wait_until_idle(
        "tray Restart",
        max_wait_s=600.0,
        poll_interval_s=5.0,
        notify_cb=notes.append,
        fetch_activity=lambda _url: next(polls),
        sleep_fn=sleep,
        clock_fn=clock,
    )

    assert result == "idle"
    assert len(notes) == 1
    assert "waiting" in notes[0].lower()


def test_p1_drone_running_waits_and_resets_idle_streak_on_blip():
    """drone_running=1 waits; a single idle poll followed by busy resets streak."""
    polls = iter([
        {"brain_busy": False, "drone_running": 1},
        {"brain_busy": False, "drone_running": 0},
        {"brain_busy": False, "drone_running": 1},
        {"brain_busy": False, "drone_running": 0},
        {"brain_busy": False, "drone_running": 0},
    ])
    notes: list[str] = []
    clock, sleep, _ = _make_fake_clock()

    result = body_launch._wait_until_idle(
        "tray Restart",
        max_wait_s=600.0,
        poll_interval_s=5.0,
        notify_cb=notes.append,
        fetch_activity=lambda _url: next(polls),
        sleep_fn=sleep,
        clock_fn=clock,
    )

    assert result == "idle"
    # Notified once even across multiple busy stretches
    assert len(notes) == 1


def test_p1_enabled_heartbeat_alone_is_not_busy():
    """An enabled heartbeat without an active turn or drone is idle."""
    calls = [0]

    def fetch(_url: str) -> dict:
        calls[0] += 1
        return {
            "brain_busy": False,
            "drone_running": 0,
            "heartbeat": {"enabled": True, "interval": 600},
        }

    notes: list[str] = []
    clock, sleep, _ = _make_fake_clock()

    result = body_launch._wait_until_idle(
        "tray Restart",
        max_wait_s=600.0,
        poll_interval_s=5.0,
        notify_cb=notes.append,
        fetch_activity=fetch,
        sleep_fn=sleep,
        clock_fn=clock,
    )

    assert result == "idle"
    assert calls[0] == 2
    assert notes == []


def test_p1_override_event_breaks_wait_immediately():
    """'Restart now anyway' override stops waiting and returns 'override'."""
    override = threading.Event()
    notes: list[str] = []
    clock, sleep, _ = _make_fake_clock()
    poll_count = [0]

    def fetch(_url: str) -> dict:
        poll_count[0] += 1
        if poll_count[0] == 2:
            override.set()
        return {"brain_busy": True, "drone_running": 0}

    result = body_launch._wait_until_idle(
        "tray Restart",
        max_wait_s=600.0,
        poll_interval_s=5.0,
        notify_cb=notes.append,
        override_event=override,
        fetch_activity=fetch,
        sleep_fn=sleep,
        clock_fn=clock,
    )

    assert result == "override"
    assert len(notes) == 1


def test_p1_unreachable_activity_proceeds_immediately():
    """Unreachable /api/activity (hung body) proceeds without deadlock."""
    notes: list[str] = []
    clock, sleep, _ = _make_fake_clock()

    def failing_fetch(_url: str) -> dict:
        raise OSError("connection refused")

    result = body_launch._wait_until_idle(
        "tray Restart",
        max_wait_s=600.0,
        poll_interval_s=5.0,
        notify_cb=notes.append,
        fetch_activity=failing_fetch,
        sleep_fn=sleep,
        clock_fn=clock,
    )

    assert result == "unreachable"


def test_p1_timeout_aborts_relaunch_and_notifies():
    """Staying busy past max_wait_s returns 'timeout' and notifies the user."""
    notes: list[str] = []
    clock, sleep, _ = _make_fake_clock()

    result = body_launch._wait_until_idle(
        "Check for update",
        max_wait_s=20.0,
        poll_interval_s=5.0,
        notify_cb=notes.append,
        fetch_activity=lambda _url: {"brain_busy": True, "drone_running": 0},
        sleep_fn=sleep,
        clock_fn=clock,
    )

    assert result == "timeout"
    assert len(notes) >= 2
    assert any(
        "staged" in n.lower() or "busy" in n.lower() or "deferred" in n.lower()
        for n in notes[1:]
    )


def test_p1_tray_wiring_override_item_and_noisy_filter():
    """Tray exposes 'Restart now anyway', gates tray restart, and silences /api/activity relay."""
    assert "def _wait_until_idle(" in BODY_LAUNCH_SRC
    assert "Restart now anyway" in BODY_LAUNCH_SRC
    assert '"/api/activity"' in BODY_LAUNCH_SRC
