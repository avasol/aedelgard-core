"""WHOSE MOVE, PROMISED WORK — docs/SPEC_whose_move_promised.md."""
import asyncio
import inspect

import pytest

from harness import scheduler as sched_mod
from harness import whose_move

MINE = "🔵 **My move \u2014 I'm working on it**"
NONE = "⚪ **Nothing waiting**"


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


@pytest.fixture(autouse=True)
def _reset():
    whose_move.set_live_turns(None)
    whose_move.set_pending_work(None)
    yield
    whose_move.set_live_turns(None)
    whose_move.set_pending_work(None)


def _na(state):
    return lambda: {"state": state}


@pytest.mark.parametrize("state", ["ready", "completed"])
def test_pending_upgrades_idle_to_working(monkeypatch, state):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na(state))
    whose_move.set_pending_work(lambda: True)
    assert whose_move.current()["state"] == "working"
    assert whose_move.chip() == MINE


@pytest.mark.parametrize("state", ["waiting_user", "working", "bogus"])
def test_pending_passes_other_states(monkeypatch, state):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na(state))
    whose_move.set_pending_work(lambda: True)
    assert whose_move.current()["state"] == state


def test_pending_false_stays_idle(monkeypatch):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na("ready"))
    whose_move.set_pending_work(lambda: False)
    assert whose_move.chip() == NONE


def test_pending_raising_counts_as_none(monkeypatch):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na("ready"))

    def boom():
        raise RuntimeError("x")
    whose_move.set_pending_work(boom)
    assert whose_move.chip() == NONE


def test_pending_unset_is_none(monkeypatch):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na("completed"))
    assert whose_move.chip() == NONE


def test_live_turn_rule_still_holds(monkeypatch):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na("ready"))
    whose_move.set_live_turns(lambda: {"tower"})
    whose_move.set_pending_work(lambda: False)
    assert whose_move.chip() == MINE


def _bare(pending, firing=None):
    s = object.__new__(sched_mod.Scheduler)
    s.pending_wake = pending
    if firing is not None:
        s._wake_firing = firing
    return s


def test_wake_pending_true_when_armed_not_firing():
    assert _bare("[SYSTEM:WAKE:T] x")._wake_pending() is True
    assert _bare("[SYSTEM:WAKE:T] x", firing=False)._wake_pending() is True


def test_wake_pending_false_when_firing_or_unarmed():
    assert _bare("[SYSTEM:WAKE:T] x", firing=True)._wake_pending() is False
    assert _bare(None)._wake_pending() is False


def test_scheduler_registers_pending_source():
    src = inspect.getsource(sched_mod)
    assert "set_pending_work(" in src and "_wake_pending" in src


def test_wake_loop_eager_line_pending_and_report_not(monkeypatch):
    monkeypatch.setattr(sched_mod, "WAKE_GRACE_SECONDS", 0)
    s = _bare("[SYSTEM:WAKE:TOPIC] resume")
    seen = {}

    async def deliver(message, channel_id=None, model=None):
        seen["eager"] = s._wake_pending()

    async def send(prompt, channel_id):
        seen["turn"] = s._wake_pending()
        return True

    s._deliver = deliver
    s._send_agent_message = send
    s._save_state = lambda: None
    run(s._wake_loop())
    assert seen == {"eager": True, "turn": False}
    assert s.pending_wake is None
    assert s._wake_pending() is False


def test_wake_loop_failed_delivery_stays_armed(monkeypatch):
    monkeypatch.setattr(sched_mod, "WAKE_GRACE_SECONDS", 0)
    s = _bare("[SYSTEM:WAKE:TOPIC] resume")

    async def deliver(message, channel_id=None, model=None):
        return None

    async def send(prompt, channel_id):
        return False

    s._deliver = deliver
    s._send_agent_message = send
    s._save_state = lambda: None
    run(s._wake_loop())
    assert s.pending_wake == "[SYSTEM:WAKE:TOPIC] resume"
