"""THE LOOP WATCH (docs/SPEC_loop_watch.md): a frozen event loop names its killer.

Born 2026-10-14: A 600 s turn deadline fired 1093 s late — the loop was
held, and nothing recorded where.
"""

import asyncio
import logging
import threading
import time
from pathlib import Path

import pytest

from harness import loop_watch

LOGGER = "aedelgard.loop_watch"


class _LoopThread:
    """A real asyncio loop on its own thread, like the body's."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.t = threading.Thread(target=self.loop.run_forever,
                                  name="test-loop", daemon=True)
        self.t.start()

    def call(self, fn):
        self.loop.call_soon_threadsafe(fn)

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.t.join(timeout=5)


@pytest.fixture
def lt():
    x = _LoopThread()
    yield x
    x.close()


def _records(caplog, level):
    return [r for r in caplog.records
            if r.name == LOGGER and r.levelno == level]


def the_blocking_culprit():
    time.sleep(1.6)


def test_disabled_by_env_returns_none(monkeypatch, lt):
    for v in ("0", "off", "false", "no"):
        monkeypatch.setenv("AEDELGARD_LOOP_WATCH_SECONDS", v)
        assert loop_watch.start(loop=lt.loop) is None
    assert not any(t.name == "aedelgard-loop-watch"
                   for t in threading.enumerate())


def test_healthy_loop_never_alarms(caplog, lt):
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    w = loop_watch.start(loop=lt.loop, stall_seconds=0.4, interval=0.05)
    try:
        time.sleep(1.2)
    finally:
        w.stop()
    assert _records(caplog, logging.ERROR) == []
    assert w.stalls == 0


def test_stall_dumps_culprit_stack_once(caplog, lt):
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    w = loop_watch.start(loop=lt.loop, stall_seconds=0.4, interval=0.05)
    try:
        time.sleep(0.3)
        lt.call(the_blocking_culprit)
        time.sleep(2.4)
    finally:
        w.stop()
    errs = _records(caplog, logging.ERROR)
    assert len(errs) == 1, [r.getMessage()[:80] for r in errs]
    msg = errs[0].getMessage()
    assert msg.startswith("LOOP STALL:")
    assert "the_blocking_culprit" in msg
    assert "test-loop" in msg
    assert w.stalls == 1


def test_dump_includes_other_threads_by_name(caplog, lt):
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    gate = threading.Event()

    def held_worker_lock_holder():
        gate.wait(10)

    other = threading.Thread(target=held_worker_lock_holder,
                             name="shadow-worker", daemon=True)
    other.start()
    w = loop_watch.start(loop=lt.loop, stall_seconds=0.4, interval=0.05)
    try:
        time.sleep(0.3)
        lt.call(the_blocking_culprit)
        time.sleep(2.4)
    finally:
        w.stop()
        gate.set()
    msg = _records(caplog, logging.ERROR)[0].getMessage()
    assert "shadow-worker" in msg
    assert "held_worker_lock_holder" in msg


def test_recovery_logs_end_with_duration(caplog, lt):
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    w = loop_watch.start(loop=lt.loop, stall_seconds=0.4, interval=0.05)
    try:
        time.sleep(0.3)
        lt.call(the_blocking_culprit)
        time.sleep(2.4)
    finally:
        w.stop()
    warns = [r.getMessage() for r in _records(caplog, logging.WARNING)
             if r.getMessage().startswith("LOOP STALL ended")]
    assert len(warns) == 1
    assert any(ch.isdigit() for ch in warns[0])


def test_second_stall_dumps_again(caplog, lt):
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    w = loop_watch.start(loop=lt.loop, stall_seconds=0.4, interval=0.05)
    try:
        time.sleep(0.3)
        lt.call(the_blocking_culprit)
        time.sleep(2.2)
        lt.call(the_blocking_culprit)
        time.sleep(2.2)
    finally:
        w.stop()
    assert len(_records(caplog, logging.ERROR)) == 2
    assert w.stalls == 2


def test_thread_is_daemon_and_stop_ends_it(lt):
    w = loop_watch.start(loop=lt.loop, stall_seconds=0.4, interval=0.05)
    ts = [t for t in threading.enumerate() if t.name == "aedelgard-loop-watch"]
    assert len(ts) == 1 and ts[0].daemon
    w.stop()
    ts[0].join(timeout=3)
    assert not ts[0].is_alive()


def test_explicit_seconds_beat_env(monkeypatch, lt):
    monkeypatch.setenv("AEDELGARD_LOOP_WATCH_SECONDS", "0")
    w = loop_watch.start(loop=lt.loop, stall_seconds=0.4, interval=0.05)
    assert w is not None
    w.stop()


def test_scheduler_wires_the_watch():
    src = (Path(__file__).resolve().parent.parent
           / "harness" / "scheduler.py").read_text(encoding="utf-8")
    assert "loop_watch" in src
    assert "Loop watch started" in src


def test_beat_detects_silent_process_or_gil_freeze_when_watcher_missed_window(caplog):
    """If the entire process (or GIL) freezes for longer than stall_seconds so
    that _watch() cannot sample mid-freeze and _beat() runs first upon recovery,
    _beat() must record the stall and log a WARNING before overwriting _last_beat."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    dummy_loop = asyncio.new_event_loop()
    try:
        w = loop_watch.LoopWatch(dummy_loop, stall_seconds=30.0, interval=1.0,
                                 logger=logging.getLogger(LOGGER))
        # Simulate an 820-second process/GIL freeze where _check() never got to run
        # before the loop's overdue _beat() callback fired on recovery.
        w._last_beat = time.monotonic() - 820.0
        w._beat()
        warns = [r.getMessage() for r in _records(caplog, logging.WARNING)
                 if r.getMessage().startswith("LOOP STALL ended")]
        assert len(warns) == 1
        assert "820." in warns[0] or "82" in warns[0]
        assert "silent" in warns[0].lower() or "freeze" in warns[0].lower()
        assert w.stalls == 1
        assert w._stalled is False
    finally:
        dummy_loop.close()
