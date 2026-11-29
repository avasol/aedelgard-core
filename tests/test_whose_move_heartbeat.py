"""WHOSE MOVE, ARMED HEARTBEAT — docs/SPEC_whose_move_heartbeat.md."""
from __future__ import annotations

import asyncio
import inspect

import pytest

from harness import heartbeat_schedule as hb_sched
from harness import scheduler as sched_mod
from harness import whose_move

MINE = "🔵 **My move \u2014 I'm working on it**"
NONE = "⚪ **Nothing waiting**"
YOURS = "🟠 **Your move \u2014 a result is waiting for you**"


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


@pytest.fixture(autouse=True)
def _reset():
    whose_move.set_live_turns(None)
    whose_move.set_pending_work(None)
    if hasattr(whose_move, "set_heartbeat_watch"):
        whose_move.set_heartbeat_watch(None)
    yield
    whose_move.set_live_turns(None)
    whose_move.set_pending_work(None)
    if hasattr(whose_move, "set_heartbeat_watch"):
        whose_move.set_heartbeat_watch(None)


def _na(state):
    return lambda: {"state": state}


@pytest.mark.parametrize("state", ["ready", "completed"])
def test_armed_heartbeat_upgrades_idle_to_watching_with_topic_and_interval(monkeypatch, state):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na(state))
    whose_move.set_heartbeat_watch(
        lambda: {"enabled": True, "interval": 5, "topic": "RELEASE_CHECK"}
    )
    cur = whose_move.current()
    assert cur["state"] == "watching"
    lbl = whose_move.label(cur)
    assert lbl == {
        "key": "mine",
        "emoji": "🔵",
        "text": "Watching RELEASE_CHECK \u00b7 every 5m",
    }
    assert whose_move.chip() == "🔵 **Watching RELEASE_CHECK \u00b7 every 5m**"


@pytest.mark.parametrize(
    "hb,expected_text",
    [
        ({"enabled": True, "interval": 10, "topic": None}, "Watching \u00b7 every 10m"),
        ({"enabled": True, "interval": 10, "topic": ""}, "Watching \u00b7 every 10m"),
        ({"enabled": True, "interval": 0, "topic": "BUILD_GATE"}, "Watching BUILD_GATE"),
        ({"enabled": True, "interval": 0, "topic": None}, "Watching"),
    ],
)
def test_watching_label_handles_missing_topic_or_interval(monkeypatch, hb, expected_text):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na("ready"))
    whose_move.set_heartbeat_watch(lambda: hb)
    lbl = whose_move.label(whose_move.current())
    assert lbl["key"] == "mine"
    assert lbl["emoji"] == "🔵"
    assert lbl["text"] == expected_text


def test_heartbeat_disabled_none_or_raising_leaves_idle_as_nothing_waiting(monkeypatch):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na("ready"))

    whose_move.set_heartbeat_watch(lambda: {"enabled": False, "interval": 5, "topic": "X"})
    assert whose_move.chip() == NONE

    whose_move.set_heartbeat_watch(lambda: None)
    assert whose_move.chip() == NONE

    def _boom():
        raise RuntimeError("broken watch")

    whose_move.set_heartbeat_watch(_boom)
    assert whose_move.chip() == NONE


def test_precedence_waiting_user_and_active_working_beat_watching(monkeypatch):
    whose_move.set_heartbeat_watch(
        lambda: {"enabled": True, "interval": 5, "topic": "RELEASE_CHECK"}
    )

    monkeypatch.setattr(whose_move.assignments, "next_action", _na("waiting_user"))
    assert whose_move.current()["state"] == "waiting_user"
    assert whose_move.chip() == YOURS

    monkeypatch.setattr(whose_move.assignments, "next_action", _na("working"))
    assert whose_move.current()["state"] == "working"
    assert whose_move.chip() == MINE

    monkeypatch.setattr(whose_move.assignments, "next_action", _na("ready"))
    whose_move.set_live_turns(lambda: {"discord"})
    assert whose_move.current()["state"] == "working"
    assert whose_move.chip() == MINE

    whose_move.set_live_turns(None)
    whose_move.set_pending_work(lambda: True)
    assert whose_move.current()["state"] == "working"
    assert whose_move.chip() == MINE


def test_presence_loop_broadcasts_when_text_changes_within_mine_key():
    states = iter([
        {"state": "working"},
        {"state": "watching", "heartbeat": {"enabled": True, "interval": 5, "topic": "RELEASE_CHECK"}},
        {"state": "watching", "heartbeat": {"enabled": True, "interval": 5, "topic": "RELEASE_CHECK"}},
        {"state": "ready"},
    ])
    sent = []

    class _Hub:
        def signature(self):
            return ("discord",)

        async def broadcast(self, kind, payload):
            sent.append((kind, payload))

    async def _nosleep(_):
        return None

    _run(
        whose_move.presence_loop(
            _Hub(), get=lambda: next(states), interval=0, max_ticks=4, sleep=_nosleep
        )
    )
    assert [p["text"] for _, p in sent] == [
        "My move \u2014 I'm working on it",
        "Watching RELEASE_CHECK \u00b7 every 5m",
        "Nothing waiting",
    ]
    assert [p["state"] for _, p in sent] == ["mine", "mine", "none"]


def test_scheduler_heartbeat_watch_and_pure_wake_pending():
    s = object.__new__(sched_mod.Scheduler)
    s.pending_wake = None
    s.heartbeat_enabled = True
    s.heartbeat_interval = 5
    s.heartbeat_prompt = "[SYSTEM:HEARTBEAT:RELEASE_CHECK] Check release log."

    # _wake_pending must remain strictly wake-only so /api/activity.pending_wake stays accurate.
    assert s._wake_pending() is False
    watch = s._heartbeat_watch()
    assert watch == {"enabled": True, "interval": 5, "topic": "RELEASE_CHECK"}

    # Bare object.__new__(Scheduler) without heartbeat attrs must never raise.
    bare = object.__new__(sched_mod.Scheduler)
    assert bare._heartbeat_watch() == {"enabled": False, "interval": 0, "topic": None}


def test_scheduler_registers_heartbeat_watch_source():
    src = inspect.getsource(sched_mod)
    assert "set_heartbeat_watch(" in src and "_heartbeat_watch" in src


def test_oneshot_heartbeat_clears_watch_before_final_delivery():
    s = object.__new__(sched_mod.Scheduler)
    s.heartbeat_enabled = True
    s.heartbeat_interval = 15
    s.heartbeat_first_delay = 15
    s.heartbeat_oneshot = True
    s.heartbeat_prompt = "[SYSTEM:HEARTBEAT:ONE_SHOT_WATCH] Verify completion."
    s._save_state = lambda: None

    assert s._heartbeat_watch()["enabled"] is True
    was_oneshot = hb_sched.consume_heartbeat_before_fire(s)
    assert was_oneshot is True
    assert s._heartbeat_watch()["enabled"] is False
