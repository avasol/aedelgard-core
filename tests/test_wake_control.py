"""Acceptance tests for wake eager-preamble control, neutral wording, and wait_idle.

Contract under test:
  1. Neutral default eager line — no private/fantasy greeting ("Mae govannen"),
     still preserves topic slug ("Resume: <TOPIC>.") and "follows" without
     claiming completion ("done", "complete", "finished").
  2. Eager control:
     - eager=False or eager="" suppresses the eager line completely.
     - eager="<custom>" emits the exact custom string.
     - eager=True forces the default eager line even on live=True wakes.
     - eager=None (default): emits eager line on deferred/restart wakes
       (live=False), suppresses it on in-process wakes (live=True).
  3. wait_idle:
     - When live=True and wait_idle is omitted (None), defaults to True.
     - When live=False and wait_idle is omitted (None), defaults to False.
     - When wait_idle=True and agent._running_turns is non-empty, _wake_loop
       waits until _running_turns clears before delivering the eager line or
       running _send_agent_message.
     - Bounded wait: if _running_turns never clears, _wake_loop stops waiting
       after WAKE_IDLE_MAX_WAIT_SECONDS and still fires the wake.
  4. State persistence & cleanup:
     - pending_wake_eager and pending_wake_wait_idle persist across
       _save_state / _load_state and clear on disarm or successful delivery.
"""

import asyncio
import json
from unittest.mock import MagicMock, patch

from harness.scheduler import (
    Scheduler,
    WAKE_IDLE_MAX_WAIT_SECONDS,
    WAKE_IDLE_POLL_SECONDS,
)


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _scheduler(tmp_path):
    agent = MagicMock()
    agent._running_turns = set()
    s = Scheduler(agent=agent, config_dir=str(tmp_path),
                  memory_dir=str(tmp_path / "memory"))
    s._loop = MagicMock()
    s._loop.is_running.return_value = True
    return s


def test_default_eager_line_is_neutral_and_non_elvish(tmp_path):
    s = _scheduler(tmp_path)
    line = s._render_wake_eager("[SYSTEM:WAKE:BUILD] resume")
    low = line.lower()
    assert "govannen" not in low
    assert "mae " not in low
    assert "Resume: BUILD." in line
    assert "follows" in low
    assert "done" not in low
    assert "complete" not in low
    assert "finished" not in low


def test_eager_false_suppresses_preamble(tmp_path, monkeypatch):
    s = _scheduler(tmp_path)
    s.arm_wake("[SYSTEM:WAKE:QUIET] run", live=False, eager=False)

    delivered = []
    turns = []

    async def _deliver(msg, channel_id=None, model=None):
        delivered.append(msg)
        return True

    async def _turn(prompt, channel_id):
        turns.append(prompt)
        return True

    async def _no_sleep(*a, **k):
        return None

    monkeypatch.setattr(s, "_deliver", _deliver)
    monkeypatch.setattr(s, "_send_agent_message", _turn)
    monkeypatch.setattr("harness.scheduler.asyncio.sleep", _no_sleep)

    run(s._wake_loop())
    assert delivered == []
    assert turns == ["[SYSTEM:WAKE:QUIET] run"]
    assert s.pending_wake is None


def test_eager_empty_string_suppresses_preamble(tmp_path, monkeypatch):
    s = _scheduler(tmp_path)
    s.arm_wake("[SYSTEM:WAKE:QUIET2] run", live=False, eager="")

    delivered = []

    async def _deliver(msg, channel_id=None, model=None):
        delivered.append(msg)
        return True

    async def _turn(prompt, channel_id):
        return True

    async def _no_sleep(*a, **k):
        return None

    monkeypatch.setattr(s, "_deliver", _deliver)
    monkeypatch.setattr(s, "_send_agent_message", _turn)
    monkeypatch.setattr("harness.scheduler.asyncio.sleep", _no_sleep)

    run(s._wake_loop())
    assert delivered == []


def test_eager_custom_string_emits_exact_text(tmp_path, monkeypatch):
    s = _scheduler(tmp_path)
    s.arm_wake("[SYSTEM:WAKE:BUILD] check", live=False, eager="Build finished — checking status.")

    delivered = []

    async def _deliver(msg, channel_id=None, model=None):
        delivered.append(msg)
        return True

    async def _turn(prompt, channel_id):
        return True

    async def _no_sleep(*a, **k):
        return None

    monkeypatch.setattr(s, "_deliver", _deliver)
    monkeypatch.setattr(s, "_send_agent_message", _turn)
    monkeypatch.setattr("harness.scheduler.asyncio.sleep", _no_sleep)

    run(s._wake_loop())
    assert delivered == ["Build finished — checking status."]


def test_live_wake_defaults_to_no_eager_and_wait_idle_true(tmp_path, monkeypatch):
    s = _scheduler(tmp_path)
    with patch("harness.scheduler.asyncio.run_coroutine_threadsafe") as rct:
        s.arm_wake("[SYSTEM:WAKE:WATCH] build done", live=True)
        rct.assert_called_once()
        rct.call_args.args[0].close()

    assert s.pending_wake_wait_idle is True

    delivered = []
    turns = []

    async def _deliver(msg, channel_id=None, model=None):
        delivered.append(msg)
        return True

    async def _turn(prompt, channel_id):
        turns.append(prompt)
        return True

    async def _no_sleep(*a, **k):
        return None

    monkeypatch.setattr(s, "_deliver", _deliver)
    monkeypatch.setattr(s, "_send_agent_message", _turn)
    monkeypatch.setattr("harness.scheduler.asyncio.sleep", _no_sleep)

    run(s._wake_loop())
    assert delivered == []
    assert turns == ["[SYSTEM:WAKE:WATCH] build done"]


def test_live_wake_with_eager_true_emits_default_eager(tmp_path, monkeypatch):
    s = _scheduler(tmp_path)
    with patch("harness.scheduler.asyncio.run_coroutine_threadsafe") as rct:
        s.arm_wake("[SYSTEM:WAKE:LIVE] go", live=True, eager=True)
        rct.call_args.args[0].close()

    delivered = []

    async def _deliver(msg, channel_id=None, model=None):
        delivered.append(msg)
        return True

    async def _turn(prompt, channel_id):
        return True

    async def _no_sleep(*a, **k):
        return None

    monkeypatch.setattr(s, "_deliver", _deliver)
    monkeypatch.setattr(s, "_send_agent_message", _turn)
    monkeypatch.setattr("harness.scheduler.asyncio.sleep", _no_sleep)

    run(s._wake_loop())
    assert len(delivered) == 1
    assert "Resume: LIVE." in delivered[0]
    assert "govannen" not in delivered[0].lower()


def test_wait_idle_polls_until_running_turns_clears(tmp_path, monkeypatch):
    s = _scheduler(tmp_path)
    s.agent._running_turns = {"turn-1"}
    s.arm_wake("[SYSTEM:WAKE:WAIT] go", live=False, eager=False, wait_idle=True)

    sleep_calls = []
    events = []

    async def _fake_sleep(secs):
        sleep_calls.append(secs)
        # Clear the active turn on the 2nd poll after the initial grace sleep
        if len(sleep_calls) >= 3:
            s.agent._running_turns.clear()
            events.append("cleared")

    async def _turn(prompt, channel_id):
        events.append("turn")
        assert len(s.agent._running_turns) == 0
        return True

    monkeypatch.setattr(s, "_send_agent_message", _turn)
    monkeypatch.setattr("harness.scheduler.asyncio.sleep", _fake_sleep)

    run(s._wake_loop())
    assert events == ["cleared", "turn"]
    assert WAKE_IDLE_POLL_SECONDS in sleep_calls[1:]


def test_wait_idle_is_bounded_and_does_not_deadlock(tmp_path, monkeypatch):
    s = _scheduler(tmp_path)
    s.agent._running_turns = {"stuck-turn"}
    s.arm_wake("[SYSTEM:WAKE:BOUNDED] go", live=False, eager=False, wait_idle=True)

    turns = []

    async def _no_sleep(secs):
        return None

    async def _turn(prompt, channel_id):
        turns.append(prompt)
        return True

    monkeypatch.setattr(s, "_send_agent_message", _turn)
    monkeypatch.setattr("harness.scheduler.asyncio.sleep", _no_sleep)
    monkeypatch.setattr("harness.scheduler.WAKE_IDLE_MAX_WAIT_SECONDS", 3.0)
    monkeypatch.setattr("harness.scheduler.WAKE_IDLE_POLL_SECONDS", 1.0)

    run(s._wake_loop())
    assert turns == ["[SYSTEM:WAKE:BOUNDED] go"]
    assert WAKE_IDLE_MAX_WAIT_SECONDS >= 60.0


def test_wake_options_persist_and_clear_on_disarm(tmp_path):
    s = _scheduler(tmp_path)
    s.arm_wake("[SYSTEM:WAKE:PERSIST] resume", live=False, eager=False, wait_idle=True)

    saved = json.loads(s._state_path.read_text())
    assert saved["pending_wake"] == "[SYSTEM:WAKE:PERSIST] resume"
    assert saved["pending_wake_eager"] is False
    assert saved["pending_wake_wait_idle"] is True

    # Reload into a fresh scheduler instance
    s2 = _scheduler(tmp_path)
    assert s2.pending_wake == "[SYSTEM:WAKE:PERSIST] resume"
    assert s2.pending_wake_eager is False
    assert s2.pending_wake_wait_idle is True

    # Disarm clears all wake options
    s2.arm_wake("")
    assert s2.pending_wake is None
    assert s2.pending_wake_eager is None
    assert s2.pending_wake_wait_idle is False
    saved2 = json.loads(s2._state_path.read_text())
    assert "pending_wake" not in saved2
    assert "pending_wake_eager" not in saved2
    assert "pending_wake_wait_idle" not in saved2
