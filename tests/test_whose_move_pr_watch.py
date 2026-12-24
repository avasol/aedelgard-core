"""Acceptance tests for whose_move PR-watch status across Discord, Scheduler, and Tower.

When watched pull requests have checks in flight (and the mind is otherwise
idle — no waiting_user result, no active/live turn, no promised wake, and no
armed heartbeat), ``whose_move`` upgrades ``ready``/``completed`` to
``watching`` with ``pr_watch=N`` -> ``🔵 Watching 1 PR`` / ``🔵 Watching N PRs``,
and Tower's ``/api/activity`` + ``chat.html`` render the identical status with
the ``.watching`` pulse dot.
"""
from __future__ import annotations

import asyncio
import inspect

import pytest

from harness import pr_life
from harness import scheduler as sched_mod
from harness import whose_move
from tower.app import create_tower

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
    if hasattr(whose_move, "set_pr_watch"):
        whose_move.set_pr_watch(None)
    yield
    whose_move.set_live_turns(None)
    whose_move.set_pending_work(None)
    if hasattr(whose_move, "set_heartbeat_watch"):
        whose_move.set_heartbeat_watch(None)
    if hasattr(whose_move, "set_pr_watch"):
        whose_move.set_pr_watch(None)


def _na(state):
    return lambda: {"state": state}


@pytest.mark.parametrize(
    "state,count,expected_text",
    [
        ("ready", 1, "Watching 1 PR"),
        ("completed", 1, "Watching 1 PR"),
        ("ready", 3, "Watching 3 PRs"),
        ("completed", 5, "Watching 5 PRs"),
    ],
)
def test_pr_watch_upgrades_idle_to_watching_singular_and_plural(monkeypatch, state, count, expected_text):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na(state))
    whose_move.set_pr_watch(lambda: count)
    cur = whose_move.current()
    assert cur["state"] == "watching"
    assert cur["pr_watch"] == count
    lbl = whose_move.label(cur)
    assert lbl == {"key": "mine", "emoji": "🔵", "text": expected_text}
    assert whose_move.chip() == f"🔵 **{expected_text}**"


@pytest.mark.parametrize("bad", [0, -2, None, False, True, "bad"])
def test_pr_watch_zero_invalid_or_raising_leaves_nothing_waiting(monkeypatch, bad):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na("ready"))
    whose_move.set_pr_watch(lambda: bad)
    assert whose_move.chip() == NONE

    def _boom():
        raise RuntimeError("watch read failed")

    whose_move.set_pr_watch(_boom)
    assert whose_move.chip() == NONE


def test_precedence_waiting_working_live_wake_and_heartbeat_beat_pr_watch(monkeypatch):
    whose_move.set_pr_watch(lambda: 2)

    monkeypatch.setattr(whose_move.assignments, "next_action", _na("waiting_user"))
    assert whose_move.chip() == YOURS

    monkeypatch.setattr(whose_move.assignments, "next_action", _na("working"))
    assert whose_move.chip() == MINE

    monkeypatch.setattr(whose_move.assignments, "next_action", _na("ready"))
    whose_move.set_live_turns(lambda: {"tower"})
    assert whose_move.chip() == MINE

    whose_move.set_live_turns(None)
    whose_move.set_pending_work(lambda: True)
    assert whose_move.chip() == MINE

    whose_move.set_pending_work(None)
    whose_move.set_heartbeat_watch(lambda: {"enabled": True, "interval": 5, "topic": "MIND_RELEASE"})
    assert whose_move.chip() == "🔵 **Watching MIND_RELEASE \u00b7 every 5m**"

    whose_move.set_heartbeat_watch(None)
    assert whose_move.chip() == "🔵 **Watching 2 PRs**"


def test_presence_loop_broadcasts_pr_watch_transitions():
    states = iter([
        {"state": "working"},
        {"state": "watching", "pr_watch": 1},
        {"state": "watching", "pr_watch": 2},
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

    _run(whose_move.presence_loop(_Hub(), get=lambda: next(states), interval=0, max_ticks=4, sleep=_nosleep))
    assert [p["text"] for _, p in sent] == [
        "My move \u2014 I'm working on it",
        "Watching 1 PR",
        "Watching 2 PRs",
        "Nothing waiting",
    ]
    assert [p["state"] for _, p in sent] == ["mine", "mine", "mine", "none"]


def test_scheduler_wires_pr_watch_and_api_activity_exposes_it(monkeypatch):
    src = inspect.getsource(sched_mod)
    assert "set_pr_watch(" in src and "_pr_watch" in src

    monkeypatch.setattr(pr_life, "in_flight_count", lambda root=None: 2, raising=False)
    bare = object.__new__(sched_mod.Scheduler)
    assert bare._pr_watch() == 2

    d = create_tower(agent=None, scheduler=bare).test_client().get("/api/activity").get_json()
    assert d["pr_watch"] == 2

    monkeypatch.setattr(pr_life, "in_flight_count", lambda root=None: 0, raising=False)
    d0 = create_tower(agent=None, scheduler=None).test_client().get("/api/activity").get_json()
    assert d0["pr_watch"] == 0

