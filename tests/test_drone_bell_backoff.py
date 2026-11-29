"""Drone bell: bounded backoff and a quota-aware pause (docs/SPEC_review_hardening.md §6).

The bell used to retry a failed completion review every 30 s forever. When the
brain's provider answered "insufficient_quota", that meant a paid call attempt
every 30 s that could never succeed. These tests pin:
  * failures back off exponentially, capped;
  * a quota-exhausted provider pauses the bell for quota_pause;
  * a success resets the backoff; idle ticks keep the normal interval;
  * markers are never lost while paused;
  * _send_agent_message records WHY a turn failed, classified narrowly.
"""
import asyncio
import logging
import types

import pytest

from harness import scheduler as sched
from harness.scheduler import Scheduler
from tests.test_drone_bell import _markers, _write_marker
from tests.test_drone_service import setup  # noqa: F401  (fixture re-used)

QUOTA_TEXT = ('openai HTTP 429: {\n  "error": {\n    "message": "You have no credits '
              'remaining. Add credits to continue using the API.",\n    "type": '
              '"insufficient_quota"\n  }\n}')


@pytest.fixture
def sleeps(monkeypatch):
    recorded = []

    async def fake_sleep(delay, *a, **k):
        recorded.append(delay)

    monkeypatch.setattr(sched.asyncio, "sleep", fake_sleep)
    return recorded


def _sender(results, kinds=None):
    """A stand-in scheduler whose send returns `results` in order and sets
    _last_send_error_kind from `kinds` (None = success / unclassified)."""
    results = list(results)
    kinds = list(kinds) if kinds is not None else [None if r else "error" for r in results]

    class S:
        _last_send_error_kind = None
        calls = 0

        async def _send_agent_message(self, prompt, channel_id):
            i = S.calls
            S.calls += 1
            self._last_send_error_kind = kinds[i] if i < len(kinds) else None
            return results[i] if i < len(results) else True

    return S()


# ── classification ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,expected", [
    (QUOTA_TEXT, True),
    ("anthropic HTTP 400: Your credit balance is too low to access the API", True),
    ("openai HTTP 429: Rate limit reached for requests per min", False),
    ("openai HTTP 500: internal error", False),
    ("", False),
])
def test_quota_classifier_is_narrow(text, expected):
    assert sched._is_quota_exhausted(RuntimeError(text)) is expected
    assert sched._is_quota_exhausted(text) is expected


def _fake_sched(respond):
    s = types.SimpleNamespace()
    s.agent = types.SimpleNamespace(respond=respond)
    delivered = []

    async def _deliver(message, channel_id=None):
        delivered.append(message)

    s._deliver = _deliver
    s.delivered = delivered
    return s


def test_send_records_quota_failure_kind():
    async def respond(prompt, channel_id=None, progress=None, **kw):
        raise RuntimeError(QUOTA_TEXT)

    s = _fake_sched(respond)
    ok = asyncio.run(Scheduler._send_agent_message(s, "hi", channel_id="heartbeat"))
    assert ok is False
    assert s._last_send_error_kind == "quota"


def test_send_records_generic_failure_kind():
    async def respond(prompt, channel_id=None, progress=None, **kw):
        raise RuntimeError("openai HTTP 500: boom")

    s = _fake_sched(respond)
    ok = asyncio.run(Scheduler._send_agent_message(s, "hi", channel_id="heartbeat"))
    assert ok is False
    assert s._last_send_error_kind == "error"


def test_send_success_clears_failure_kind():
    async def respond(prompt, channel_id=None, progress=None, **kw):
        return "all good"

    s = _fake_sched(respond)
    s._last_send_error_kind = "quota"
    ok = asyncio.run(Scheduler._send_agent_message(s, "hi", channel_id="heartbeat"))
    assert ok is True
    assert s._last_send_error_kind is None
    assert s.delivered == ["all good"]


# ── the bell's pacing ────────────────────────────────────────────────────────

def test_generic_failures_back_off_exponentially_and_cap(setup, sleeps):
    data, _ = setup()
    _write_marker(data, "aaa111")
    s = _sender([False] * 5)
    asyncio.run(Scheduler._drone_bell_loop(s, first_delay=0, interval=30, max_ticks=5,
                                           max_backoff=240, quota_pause=900))
    assert sleeps == [0, 60, 120, 240, 240]
    assert [p.name for p in _markers(data)] == ["aaa111.json"]   # never lost


def test_quota_failure_pauses_for_quota_pause(setup, sleeps, caplog):
    data, _ = setup()
    _write_marker(data, "aaa111")
    s = _sender([False, False, True], kinds=["quota", "quota", None])
    with caplog.at_level(logging.WARNING, logger=sched.log.name):
        asyncio.run(Scheduler._drone_bell_loop(s, first_delay=0, interval=30, max_ticks=3,
                                               max_backoff=240, quota_pause=900))
    assert sleeps == [0, 900, 900]
    assert any("quota" in r.getMessage().lower() for r in caplog.records)
    assert _markers(data) == []                        # third tick delivered


def test_success_resets_backoff(setup, sleeps):
    data, _ = setup()
    _write_marker(data, "aaa111")
    results = [False, False, True, False]

    class S:
        n = 0
        _last_send_error_kind = None

        async def _send_agent_message(self, prompt, channel_id):
            r = results[S.n] if S.n < len(results) else True
            S.n += 1
            self._last_send_error_kind = None if r else "error"
            if S.n == 3:
                _write_marker(data, "bbb222")      # a new job ends after success
            return r

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=30, max_ticks=5,
                                           max_backoff=240, quota_pause=900))
    # fail(60) fail(120) ok(30) fail-on-new-marker(60) -> 5th tick ends the loop
    assert sleeps == [0, 60, 120, 30, 60]


def test_idle_ticks_keep_the_normal_interval(setup, sleeps):
    setup()
    s = _sender([])
    asyncio.run(Scheduler._drone_bell_loop(s, first_delay=5, interval=30, max_ticks=3,
                                           max_backoff=240, quota_pause=900))
    assert sleeps == [5, 30, 30]
    assert type(s).calls == 0


def test_a_raising_send_also_backs_off_and_keeps_markers(setup, sleeps):
    data, _ = setup()
    _write_marker(data, "aaa111")

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            raise RuntimeError(QUOTA_TEXT)

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=30, max_ticks=3,
                                           max_backoff=240, quota_pause=900))
    assert sleeps == [0, 900, 900]
    assert [p.name for p in _markers(data)] == ["aaa111.json"]


def test_defaults_are_bounded():
    import inspect
    sig = inspect.signature(Scheduler._drone_bell_loop)
    assert 300 <= sig.parameters["max_backoff"].default <= 3600
    assert 600 <= sig.parameters["quota_pause"].default <= 3600
