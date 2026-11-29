"""The drone bell waits for a live turn (docs/SPEC_turn_exclusion.md)."""
import asyncio
import logging

import pytest

from harness import agent as ag
from harness import scheduler as sched
from harness.scheduler import Scheduler
from tests.test_drone_bell import _markers, _write_marker
from tests.test_drone_service import setup  # noqa: F401  (fixture re-used)


@pytest.fixture
def sleeps(monkeypatch):
    recorded = []

    async def fake_sleep(delay, *a, **k):
        recorded.append(delay)

    monkeypatch.setattr(sched.asyncio, "sleep", fake_sleep)
    return recorded


# ── the agent knows which channels are live ─────────────────────────────────

def _bare_agent():
    a = object.__new__(ag.GaladrielAgent)
    a._running_turns = set()
    a._halted_turns = set()
    a._turn_plans = {}
    a.memory = None
    a.working_dir = "."
    return a


def test_live_channels_on_bare_agent_is_empty():
    assert ag.GaladrielAgent.live_channels(_bare_agent()) == set()


def test_respond_registers_and_releases_its_channel():
    a = _bare_agent()
    seen = {}

    async def inner(user_message, channel_id, progress, turn_id, **kw):
        seen["live"] = set(a.live_channels())
        return "ok"
    a._respond_inner = inner
    asyncio.run(ag.GaladrielAgent.respond(a, "hi", channel_id="tower", turn_id="t1"))
    assert seen["live"] == {"tower"}
    assert a.live_channels() == set()


def test_channel_released_even_when_turn_raises():
    a = _bare_agent()

    async def boom(user_message, channel_id, progress, turn_id, **kw):
        raise RuntimeError("provider exploded")
    a._respond_inner = boom
    with pytest.raises(RuntimeError):
        asyncio.run(ag.GaladrielAgent.respond(a, "hi", channel_id="tower", turn_id="t2"))
    assert a.live_channels() == set()


def test_two_live_turns_both_visible():
    a = _bare_agent()
    seen = {}

    async def inner(user_message, channel_id, progress, turn_id, **kw):
        if channel_id == "tower":
            await asyncio.sleep(0.05)
            seen["live"] = set(a.live_channels())
        else:
            await asyncio.sleep(0.1)
        return "ok"
    a._respond_inner = inner

    async def both():
        await asyncio.gather(
            ag.GaladrielAgent.respond(a, "a", channel_id="tower", turn_id="x1"),
            ag.GaladrielAgent.respond(a, "b", channel_id="drone", turn_id="x2"))
    asyncio.run(both())
    assert seen["live"] == {"tower", "drone"}
    assert a.live_channels() == set()


# ── the bell defers ─────────────────────────────────────────────────────────

class _Agent:
    def __init__(self, schedule):
        self._schedule = list(schedule)   # one entry per live_channels() call

    def live_channels(self):
        return set(self._schedule.pop(0)) if self._schedule else set()


def _bell(live_schedule, results=None):
    results = list(results or [])

    class S:
        _last_send_error_kind = None
        sends = []
        remaining_at_send = []
        announced = []

        async def _send_agent_message(self, prompt, channel_id):
            S.sends.append(channel_id)
            S.remaining_at_send.append(len(self.agent._schedule) if hasattr(self, "agent") else None)
            return results.pop(0) if results else True

        async def _announce_drone_finished(self, markers):
            S.announced.append(sorted(m.get("id") for m in markers))

    s = S()
    s.agent = _Agent(live_schedule)
    return s


def test_bell_defers_while_a_turn_is_live_then_delivers(setup, sleeps):
    data, _ = setup()
    _write_marker(data, "aaa111")
    s = _bell([{"1476"}, {"1476"}, set()])
    asyncio.run(Scheduler._drone_bell_loop(s, first_delay=0, interval=30, max_ticks=3))
    assert s.sends == ["drone"]                    # only once the turn ended
    assert s.remaining_at_send == [0]              # i.e. on the third tick
    assert _markers(data) == []                    # delivered on the third tick
    assert sleeps == [0, 30, 30]                   # deferral is not a failure


def test_deferring_leaves_markers_unclaimed(setup, sleeps):
    data, _ = setup()
    _write_marker(data, "aaa111")
    s = _bell([{"tower"}])
    asyncio.run(Scheduler._drone_bell_loop(s, first_delay=0, interval=30, max_ticks=1))
    assert s.sends == []
    assert [p.name for p in _markers(data)] == ["aaa111.json"]
    inflight = data / "drone" / "done" / "inflight"
    assert not inflight.exists() or not list(inflight.glob("*.json"))


def test_bell_defers_to_a_live_turn_on_its_own_channel_too(setup, sleeps):
    data, _ = setup()
    _write_marker(data, "aaa111")
    s = _bell([{"drone"}])
    asyncio.run(Scheduler._drone_bell_loop(s, first_delay=0, interval=30, max_ticks=1))
    assert s.sends == []


def test_notice_still_announced_while_deferring(setup, sleeps):
    data, _ = setup()
    _write_marker(data, "aaa111")
    s = _bell([{"tower"}])
    asyncio.run(Scheduler._drone_bell_loop(s, first_delay=0, interval=30, max_ticks=1))
    assert s.sends == []                           # review deferred...
    assert ["aaa111"] in s.announced               # ...but the notice went out


def test_defer_limit_prevents_starvation(setup, sleeps, caplog):
    data, _ = setup()
    _write_marker(data, "aaa111")
    s = _bell([{"tower"}] * 10)
    with caplog.at_level(logging.WARNING, logger=sched.log.name):
        asyncio.run(Scheduler._drone_bell_loop(s, first_delay=0, interval=30,
                                               max_ticks=4, defer_limit=90))
    # deferred 30+30+30 = 90s, then proceeds on the 4th tick despite the live turn
    assert s.sends == ["drone"]
    assert _markers(data) == []
    assert any("defer" in r.getMessage().lower() for r in caplog.records)


def test_deferral_does_not_grow_or_reset_backoff(setup, sleeps):
    data, _ = setup()
    _write_marker(data, "aaa111")
    # fail, defer, fail: backoff continues 60 -> (defer 30) -> 120
    s = _bell([set(), {"tower"}, set(), set()], results=[False, False, True])
    asyncio.run(Scheduler._drone_bell_loop(s, first_delay=0, interval=30, max_ticks=4,
                                           max_backoff=1800))
    assert sleeps == [0, 60, 30, 120]


def test_no_agent_never_defers(setup, sleeps):
    data, _ = setup()
    _write_marker(data, "aaa111")
    s = _bell([])
    del s.agent
    asyncio.run(Scheduler._drone_bell_loop(s, first_delay=0, interval=30, max_ticks=1))
    assert s.sends == ["drone"]


def test_idle_bell_does_not_consult_or_defer(setup, sleeps):
    """With nothing waiting, a live turn changes nothing: normal interval."""
    data, _ = setup()
    s = _bell([{"tower"}] * 3)
    asyncio.run(Scheduler._drone_bell_loop(s, first_delay=0, interval=30, max_ticks=3))
    assert s.sends == []
    assert sleeps == [0, 30, 30]
