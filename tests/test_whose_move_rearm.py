"""WHOSE MOVE, PROMISED WORK — a wake armed after an earlier wake fired in the
same process is promised work again (docs/SPEC_whose_move_promised.md)."""
from harness.scheduler import Scheduler


def _bare():
    s = object.__new__(Scheduler)
    s.pending_wake = None
    s._wake_firing = False
    s._save_state = lambda: None
    s._loop = None
    s._wake_task = None
    return s


def test_rearm_after_fired_wake_counts_as_pending():
    s = _bare()
    s.pending_wake = "first"
    s._wake_firing = True          # the first wake's turn ran in this process
    s.arm_wake("second")           # a new promise, deferred to next start
    assert s._wake_pending() is True


def test_disarm_is_not_pending():
    s = _bare()
    s.arm_wake("x")
    s.arm_wake("")
    assert s._wake_pending() is False
