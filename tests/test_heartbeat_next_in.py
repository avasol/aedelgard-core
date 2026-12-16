"""One clock for every heartbeat countdown (heartbeat_schedule.next_fire_in).

The Tower's top bar, the header pill and /status used started_at + k*interval,
which ignores first_delay: armed with first_delay=15m, interval=10m, 14m45s in,
they said "next check in 5:15" while the loop fired 15 s later.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace

from harness import heartbeat_schedule as hb
from harness import status_board as sb


def S(**kw):
    base = dict(heartbeat_enabled=True, heartbeat_interval=10, heartbeat_started_at=1000.0,
                heartbeat_next_fire_at=None, _heartbeat_due_at=None)
    base.update(kw)
    return SimpleNamespace(**base)


def test_first_delay_is_honoured_where_modulo_was_not():
    armed = 1000.0
    s = S(heartbeat_started_at=armed, _heartbeat_due_at=armed + 15 * 60)
    now = armed + 14 * 60 + 45
    assert hb.next_fire_in(s, now) == 15.0
    modulo = 600 - ((now - armed) % 600)   # what the Tower used to show
    assert round(modulo) == 315


def test_live_loop_clock_wins_over_the_persisted_one():
    s = S(heartbeat_next_fire_at=2000.0, _heartbeat_due_at=1900.0)
    assert hb.next_fire_in(s, 1800.0) == 100.0
    s._heartbeat_due_at = None
    assert hb.next_fire_in(s, 1800.0) == 200.0


def test_off_unknown_and_overdue():
    assert hb.next_fire_in(S(heartbeat_enabled=False, _heartbeat_due_at=5.0), 0.0) is None
    assert hb.next_fire_in(S(), 0.0) is None
    assert hb.next_fire_in(S(_heartbeat_due_at=10.0), 50.0) == 0.0


def test_status_board_reads_the_same_clock():
    cet = timezone(timedelta(hours=1))
    now = datetime(2026, 12, 16, 12, 0, tzinfo=cet)
    sched = {"heartbeat_enabled": True, "heartbeat_interval": 10,
             "heartbeat_started_at": (now - timedelta(minutes=14, seconds=45)).timestamp(),
             "heartbeat_next_in": 15.0}
    line = sb.rhythm_lines(sched, now, time(8, 0))[1]
    assert "next 12:00" in line   # 15 s away, not 12:05
