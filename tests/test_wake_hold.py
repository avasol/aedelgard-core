"""THE HUSH BEFORE A SELF-WAKE (harness/wake_hold.py).

Contract:
  1. The Tower holds the operator from HOLD_WINDOW_S before a timed self-wake
     until her own turn ends; a Tower turn, a far wake, or a dead (stale) clock
     never holds. A wake waiting on drones does not hold either.
  2. A due wake waits for the drones that were out when its timer started
     (running or undelivered), never for drones dispatched later, bounded by
     DRONE_WAIT_CAP_S; then for a live conversation turn, bounded.
  3. Prompts held for a wake stay sealed while the hold lasts, then compose
     as one message with a note that says why they were held.
  4. Nothing is dropped.
"""
from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest
from flask import Flask

from harness import drone_service
from harness import prompt_buffer as pb
from harness import wake_control
from harness import wake_hold
from tower.buffer_routes import register_buffer

log = logging.getLogger("test_wake_hold")


class FakeAgent:
    def __init__(self, scheduler=None):
        self._running_turns: set[str] = set()
        self._running_channels: dict[str, str] = {}
        self.scheduler = scheduler

    def start(self, turn_id, channel):
        self._running_turns.add(turn_id)
        self._running_channels[turn_id] = channel

    def end(self, turn_id):
        self._running_turns.discard(turn_id)
        self._running_channels.pop(turn_id, None)


def sched(**kw):
    base = dict(pending_wake=None, _wake_firing=False, _wake_due_at=None,
                heartbeat_enabled=False, _heartbeat_due_at=None, _wake_gate=None)
    base.update(kw)
    return SimpleNamespace(**base)


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ── 1. status ────────────────────────────────────────────────────────────

def test_no_scheduler_never_holds():
    assert wake_hold.status(FakeAgent())["hold"] is False


def test_heartbeat_inside_window_holds_with_countdown():
    s = sched(heartbeat_enabled=True, _heartbeat_due_at=1060.0)
    st = wake_hold.status(FakeAgent(s), now=1000.0)
    assert st["hold"] is True and st["phase"] == "due"
    assert st["kind"] == "Heartbeat" and st["seconds"] == 60


def test_heartbeat_outside_window_does_not_hold_but_reports_next():
    s = sched(heartbeat_enabled=True, _heartbeat_due_at=1000.0 + wake_hold.HOLD_WINDOW_S + 30)
    st = wake_hold.status(FakeAgent(s), now=1000.0)
    assert st["hold"] is False and st["next_s"] == int(wake_hold.HOLD_WINDOW_S + 30)


def test_stale_clock_from_a_dead_loop_never_holds():
    s = sched(heartbeat_enabled=True, _heartbeat_due_at=1000.0 - wake_hold.STALE_S - 5)
    assert wake_hold.status(FakeAgent(s), now=1000.0)["hold"] is False


def test_disabled_heartbeat_and_fired_wake_do_not_hold():
    s = sched(heartbeat_enabled=False, _heartbeat_due_at=1010.0,
              pending_wake="x", _wake_firing=True, _wake_due_at=1005.0)
    assert wake_hold.status(FakeAgent(s), now=1000.0)["hold"] is False


def test_armed_live_wake_holds():
    s = sched(pending_wake="[SYSTEM:WAKE:T] go", _wake_due_at=1008.0)
    st = wake_hold.status(FakeAgent(s), now=1000.0)
    assert st["hold"] and st["kind"] == "Wake" and st["seconds"] == 8


def test_own_turn_holds_but_tower_and_background_turns_do_not():
    agent = FakeAgent(sched())
    agent.start("t1", "tower")
    agent.start("t2", "steward")
    assert wake_hold.status(agent)["hold"] is False
    agent.start("t3", "heartbeat")
    st = wake_hold.status(agent)
    assert st["hold"] and st["phase"] == "turn" and st["kind"] == "Heartbeat"


def test_waiting_on_drones_is_shown_but_does_not_hold():
    s = sched(_wake_gate={"kind": "Heartbeat", "phase": "drones", "drones": 2})
    st = wake_hold.status(FakeAgent(s))
    assert st["hold"] is False and st["phase"] == "drones" and st["drones"] == 2
    s._wake_gate = {"kind": "Heartbeat", "phase": "firing", "drones": 0}
    assert wake_hold.status(FakeAgent(s))["hold"] is True


# ── 2. gate ──────────────────────────────────────────────────────────────

class Clock:
    def __init__(self, on_tick=None):
        self.t = 0.0
        self.on_tick = on_tick

    async def sleep(self, s):
        self.t += s
        if self.on_tick:
            self.on_tick(self.t)


def test_gate_waits_for_its_drones_then_fires(monkeypatch):
    out = {"a", "b", "late"}
    monkeypatch.setattr(wake_hold, "drones_out", lambda: frozenset(out))
    s = sched(agent=FakeAgent())
    seen = []

    def tick(t):
        seen.append(dict(s._wake_gate or {}))
        if t >= 5:
            out.discard("a")
        if t >= 9:
            out.discard("b")   # "late" keeps flying: dispatched after the timer
    clock = Clock(tick)
    run(wake_hold.gate(s, "Heartbeat", frozenset({"a", "b"}), sleep_fn=clock.sleep, log=log))
    assert clock.t == 9
    assert seen[0] == {"kind": "Heartbeat", "phase": "drones", "drones": 2}
    assert s._wake_gate["phase"] == "firing"
    wake_hold.gate_done(s)
    assert s._wake_gate is None


def test_gate_drone_wait_is_capped(monkeypatch):
    monkeypatch.setattr(wake_hold, "drones_out", lambda: frozenset({"a"}))
    s = sched(agent=FakeAgent())
    clock = Clock()
    run(wake_hold.gate(s, "Wake", frozenset({"a"}), sleep_fn=clock.sleep, log=log))
    assert clock.t == wake_hold.DRONE_WAIT_CAP_S


def test_gate_without_drones_does_not_wait(monkeypatch):
    monkeypatch.setattr(wake_hold, "drones_out", lambda: frozenset({"other"}))
    s = sched(agent=FakeAgent())
    clock = Clock()
    run(wake_hold.gate(s, "Wake", frozenset(), sleep_fn=clock.sleep, log=log))
    assert clock.t == 0


def test_gate_waits_for_a_live_turn_only_when_asked():
    agent = FakeAgent()
    agent.start("op", "tower")
    s = sched(agent=agent)
    clock = Clock(lambda t: agent.end("op") if t >= 3 else None)
    run(wake_hold.gate(s, "Heartbeat", frozenset(), sleep_fn=clock.sleep, log=log))
    assert clock.t == 3
    agent.start("op2", "tower")
    clock2 = Clock()
    run(wake_hold.gate(s, "Wake", frozenset(), sleep_fn=clock2.sleep, log=log, wait_idle=False))
    assert clock2.t == 0


def test_pending_ids_counts_running_and_undelivered(monkeypatch):
    monkeypatch.setattr(drone_service, "_running", {"r1": True})
    monkeypatch.setattr(drone_service, "_waiting", {"w1"})
    assert drone_service.pending_ids() == frozenset({"r1", "w1"})


# ── wake loop wiring ─────────────────────────────────────────────────────

def test_wake_loop_sets_clock_gates_on_drones_and_clears(monkeypatch):
    out = {"d1"}
    monkeypatch.setattr(wake_hold, "drones_out", lambda: frozenset(out))
    sent = []

    class S:
        pending_wake = "[SYSTEM:WAKE:T] check"
        pending_wake_wait_idle = False
        pending_wake_eager = False
        pending_wake_live = True
        _wake_firing = False
        agent = FakeAgent()

        def _resolve_wake_eager(self, p):
            return None

        async def _send_agent_message(self, prompt, channel_id):
            sent.append((prompt, channel_id, dict(self._wake_gate or {})))
            return True

        def _save_state(self):
            pass

    s = S()
    clocks = []

    async def sleep(sec):
        clocks.append(s._wake_due_at)
        if len(clocks) == 4:
            out.clear()
    run(wake_control.run_wake_loop(s, grace_seconds=8, sleep_fn=sleep,
                                   cancelled_error=asyncio.CancelledError, log=log))
    assert clocks[0] is not None          # the Tower had a clock to count down
    assert len(clocks) == 4               # grace + three drone polls
    assert sent and sent[0][1] == "wake" and sent[0][2]["phase"] == "firing"
    assert s._wake_due_at is None and s._wake_gate is None


# ── 3. buffer ────────────────────────────────────────────────────────────

def test_wake_held_prompt_is_sealed_while_hushed(tmp_path):
    buf = pb.PromptBuffer(tmp_path / "b.json")
    item = buf.hold("hello", None, wake="Heartbeat")
    assert buf.items(None, hushed=True)[0]["ready"] is False
    with pytest.raises(pb.HoldRefused):
        buf.take([item["sha"]], None, hushed=True)
    assert buf.items(None)[0]["ready"] is True
    taken = buf.take([item["sha"]], None)
    msg = pb.compose(taken)
    assert "heartbeat turn was due or running" in msg and "hello" in msg


def test_routes_hold_for_the_wake_and_release_after(tmp_path):
    s = sched(heartbeat_enabled=True)
    agent = FakeAgent(s)
    app = Flask(__name__)
    register_buffer(app, agent, tmp_path)
    c = app.test_client()
    agent.start("hb", "heartbeat")
    d = c.post("/api/chat/buffer", json={"text": "are you there?"}).get_json()
    assert d["wake"]["hold"] is True
    held = d["held"][0]
    assert held["wake"] == "Heartbeat" and held["turn_id"] == "hb" and held["ready"] is False
    assert c.post("/api/chat/buffer/compose", json={"shas": [held["sha"]]}).status_code == 409
    agent.end("hb")
    d = c.get("/api/chat/buffer").get_json()
    assert d["wake"]["hold"] is False and d["held"][0]["ready"] is True
    r = c.post("/api/chat/buffer/compose", json={"shas": [held["sha"]]}).get_json()
    assert "are you there?" in r["message"]


def test_heartbeat_tick_waits_for_drones_out_when_its_timer_started(monkeypatch):
    from harness import heartbeat_schedule as hb
    out = {"d1"}
    monkeypatch.setattr(wake_hold, "drones_out", lambda: frozenset(out))
    monkeypatch.setattr(hb, "next_heartbeat_sleep_seconds", lambda _s: 90)
    fired = []

    class S:
        heartbeat_enabled = True
        heartbeat_oneshot = True
        heartbeat_first_delay = None
        heartbeat_next_fire_at = None
        heartbeat_prompt = "[SYSTEM:HEARTBEAT:T] check"
        heartbeat_interval = 5
        _heartbeat_gen = 1
        agent = FakeAgent()

        def _save_state(self):
            pass

        async def _send_agent_message(self, prompt, channel_id):
            fired.append((polls[0], dict(self._wake_gate or {})))

    s = S()
    polls = [0]
    dues = []

    async def sleep(sec):
        dues.append(getattr(s, "_heartbeat_due_at", None))
        if sec == wake_hold.POLL_S:
            polls[0] += 1
            if polls[0] == 3:
                out.clear()
    run(hb.run_heartbeat_loop(s, gen=1, sleep_fn=sleep))
    assert dues[0] is not None                      # the Tower could count down
    assert fired == [(3, {"kind": "Heartbeat", "phase": "firing", "drones": 0})]
    assert s._wake_gate is None and s._heartbeat_due_at is None


def test_cancel_mid_gate_clears_it_and_never_seals_the_operator(monkeypatch):
    monkeypatch.setattr(wake_hold, "drones_out", lambda: frozenset({"a"}))
    s = sched(agent=FakeAgent())
    agent = FakeAgent(s)

    async def sleep(_):
        assert wake_hold.status(agent)["hold"] is False   # waiting on drones never holds
        raise asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        run(wake_hold.gate(s, "Heartbeat", frozenset({"a"}), sleep_fn=sleep, log=log))
    assert s._wake_gate is None and wake_hold.status(agent)["hold"] is False


def test_heartbeat_loop_cancelled_mid_gate_leaves_no_hold(monkeypatch):
    from harness import heartbeat_schedule as hb
    monkeypatch.setattr(wake_hold, "drones_out", lambda: frozenset({"d1"}))
    monkeypatch.setattr(hb, "next_heartbeat_sleep_seconds", lambda _s: 90)

    class S:
        heartbeat_enabled = True
        heartbeat_oneshot = False
        heartbeat_first_delay = None
        heartbeat_next_fire_at = None
        heartbeat_prompt = "x"
        heartbeat_interval = 5
        _heartbeat_gen = 1
        agent = FakeAgent()

        def _save_state(self):
            pass

        async def _send_agent_message(self, prompt, channel_id):
            raise AssertionError("must not fire")

    s = S()

    async def sleep(sec):
        if sec == wake_hold.POLL_S:
            raise asyncio.CancelledError   # disabled/re-armed while it waited on drones
    run(hb.run_heartbeat_loop(s, gen=1, sleep_fn=sleep))
    assert s._wake_gate is None
    assert wake_hold.status(FakeAgent(s))["hold"] is False


def test_waiting_on_another_turn_is_its_own_phase_and_does_not_hold():
    agent = FakeAgent()
    agent.start("op", "tower")
    s = sched(agent=agent)
    phases = []

    async def sleep(_):
        phases.append(s._wake_gate["phase"])
        assert wake_hold.status(FakeAgent(s))["hold"] is False
        agent.end("op")
    run(wake_hold.gate(s, "Heartbeat", frozenset(), sleep_fn=sleep, log=log))
    assert phases == ["idle_wait"] and s._wake_gate["phase"] == "firing"


def test_wake_loop_wait_idle_does_not_hold_as_firing_while_waiting():
    """Bug 1: run_wake_loop with pending_wake_wait_idle=True must report
    phase='idle_wait' (hold=False) during _wait_for_wake_idle(), and only
    enter phase='firing' (hold=True) once idle wait returns."""
    from harness import wake_control

    seen_during_idle = {}
    seen_during_send = {}

    class S:
        pending_wake = "[SYSTEM:WAKE:TEST] resume"
        pending_wake_wait_idle = True
        _wake_firing = False
        _wake_due_at = None
        _wake_gate = None
        agent = FakeAgent()

        def _resolve_wake_eager(self, prompt):
            return None

        async def _wait_for_wake_idle(self):
            seen_during_idle.update(wake_hold.status(FakeAgent(self)))

        async def _send_agent_message(self, prompt, channel_id):
            seen_during_send.update(wake_hold.status(FakeAgent(self)))
            return True

        def _save_state(self):
            pass

    s = S()

    async def no_sleep(_):
        return None

    run(wake_control.run_wake_loop(
        s, grace_seconds=0, sleep_fn=no_sleep,
        cancelled_error=asyncio.CancelledError, log=log,
    ))
    assert seen_during_idle["phase"] == "idle_wait"
    assert seen_during_idle["hold"] is False
    assert seen_during_send["phase"] == "firing"
    assert seen_during_send["hold"] is True
    assert s._wake_gate is None


def test_overlapping_wake_and_heartbeat_gates_do_not_clobber_each_other():
    """Bug 2: Wake finishing/cancelling must not wipe a Heartbeat's active
    firing gate (and vice versa), and a firing gate takes precedence in status()."""
    from harness import wake_control

    s = sched()
    # Heartbeat is currently in firing phase (holding the operator).
    run(wake_hold.gate(s, "Heartbeat", frozenset(), sleep_fn=_no_sleep, log=log, wait_idle=False))
    assert wake_hold.status(FakeAgent(s))["kind"] == "Heartbeat"
    assert wake_hold.status(FakeAgent(s))["hold"] is True

    # A Wake loop starts and exits early (pending_wake cleared), hitting its finally.
    s.pending_wake = None
    run(wake_control.run_wake_loop(
        s, grace_seconds=0, sleep_fn=_no_sleep,
        cancelled_error=asyncio.CancelledError, log=log,
    ))
    # Heartbeat's firing gate must still be intact and holding!
    st = wake_hold.status(FakeAgent(s))
    assert st["kind"] == "Heartbeat"
    assert st["phase"] == "firing"
    assert st["hold"] is True

    # Clearing Heartbeat specifically now releases the hold.
    wake_hold.gate_done(s, "Heartbeat")
    assert wake_hold.status(FakeAgent(s))["hold"] is False
    assert s._wake_gate is None


async def _no_sleep(_):
    return None

