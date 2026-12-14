"""Acceptance tests for calm readiness status during legitimate palace busy work.

Verifies:
1. palace_io.hold(op) records active_lock_holder() (op, since, elapsed, thread), preserves
   outermost op on nested re-entry, and clears on outermost exit.
2. active_lock_holder() is readable without blocking on palace_io.LOCK.
3. @palace_io.locked continues to work as a bare decorator AND records active_lock_holder().
4. When a tracked operation holds palace_io.LOCK for less than _PALACE_LOCK_WEDGE_SECONDS,
   readiness.check() returns promptly with memory ok=True, ready=True, and a calm
   'palace busy (<op>)' detail (never 'wedged').
5. When a tracked operation holds palace_io.LOCK past _PALACE_LOCK_WEDGE_SECONDS,
   readiness.check() returns promptly with memory ok=False, ready=False, and a
   'palace lock wedged (<op>, ...)' detail.
6. When an untracked raw `with palace_io.LOCK:` holds the lock, readiness.check() still
   returns promptly with memory ok=False, ready=False, and 'palace lock wedged (busy)'.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from types import SimpleNamespace


def _make_palace_dir(tmp_path):
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    con = sqlite3.connect(str(palace_dir / "chroma.sqlite3"))
    con.execute("CREATE TABLE embeddings (id TEXT)")
    con.commit()
    con.close()
    return palace_dir


def _run_readiness(readiness, palace_dir):
    return readiness.check(
        palace_path=str(palace_dir),
        palace_off=False,
        scheduler=SimpleNamespace(_loop=SimpleNamespace(is_running=lambda: True)),
        tool_defs=[{}],
        disk_usage=lambda _: SimpleNamespace(
            total=100 << 30, used=40 << 30, free=60 << 30
        ),
    )


def test_palace_io_hold_tracks_nested_op_and_clears():
    from harness import palace_io

    assert palace_io.active_lock_holder() is None

    with palace_io.hold("indexing"):
        h1 = palace_io.active_lock_holder()
        assert h1 is not None
        assert h1["op"] == "indexing"
        assert h1["elapsed"] >= 0.0
        assert isinstance(h1["since"], float)
        assert h1["thread"]

        # Nested hold preserves outermost op and timestamp
        with palace_io.hold("inner-read"):
            h2 = palace_io.active_lock_holder()
            assert h2 is not None
            assert h2["op"] == "indexing"
            assert h2["since"] == h1["since"]

        # Still held after inner exits
        h3 = palace_io.active_lock_holder()
        assert h3 is not None
        assert h3["op"] == "indexing"

    assert palace_io.active_lock_holder() is None


def test_locked_decorator_records_active_holder():
    from harness import palace_io

    seen = []

    @palace_io.locked
    def _sample_op():
        seen.append(palace_io.active_lock_holder())
        return 42

    assert _sample_op() == 42
    assert len(seen) == 1 and seen[0] is not None
    assert "_sample_op" in seen[0]["op"] or seen[0]["op"]
    assert palace_io.active_lock_holder() is None


def test_readiness_reports_calm_busy_during_legitimate_tracked_operation(tmp_path, monkeypatch):
    from harness import palace_io, readiness

    palace_dir = _make_palace_dir(tmp_path)
    monkeypatch.setattr(readiness, "_PALACE_LOCK_PROBE_TIMEOUT", 0.15, raising=False)
    monkeypatch.setattr(readiness, "_PALACE_LOCK_WEDGE_SECONDS", 120.0, raising=False)

    held = threading.Event()
    release = threading.Event()

    def indexer():
        with palace_io.hold("indexing"):
            held.set()
            release.wait(10)

    t = threading.Thread(target=indexer, daemon=True)
    t.start()
    assert held.wait(5)

    try:
        t0 = time.monotonic()
        res = _run_readiness(readiness, palace_dir)
        elapsed = time.monotonic() - t0
    finally:
        release.set()
        t.join(5)

    assert elapsed < 2.0, f"readiness.check() hung for {elapsed:.2f}s"
    mem = res["checks"][0]
    assert mem["name"] == "memory"
    assert mem["ok"] is True, f"Legitimate busy op should not fail readiness: {mem}"
    assert "busy" in mem["detail"].lower() and "indexing" in mem["detail"].lower(), mem
    assert "wedged" not in mem["detail"].lower(), mem
    assert res["ready"] is True


def test_readiness_reports_wedged_when_tracked_operation_exceeds_threshold(tmp_path, monkeypatch):
    from harness import palace_io, readiness

    palace_dir = _make_palace_dir(tmp_path)
    monkeypatch.setattr(readiness, "_PALACE_LOCK_PROBE_TIMEOUT", 0.15, raising=False)
    monkeypatch.setattr(readiness, "_PALACE_LOCK_WEDGE_SECONDS", 0.05, raising=False)

    held = threading.Event()
    release = threading.Event()

    def stalled_miner():
        with palace_io.hold("mining"):
            held.set()
            release.wait(10)

    t = threading.Thread(target=stalled_miner, daemon=True)
    t.start()
    assert held.wait(5)
    time.sleep(0.08)

    try:
        t0 = time.monotonic()
        res = _run_readiness(readiness, palace_dir)
        elapsed = time.monotonic() - t0
    finally:
        release.set()
        t.join(5)

    assert elapsed < 2.0
    mem = res["checks"][0]
    assert mem["name"] == "memory"
    assert mem["ok"] is False, f"Stalled tracked op past threshold must fail readiness: {mem}"
    assert "wedged" in mem["detail"].lower() and "mining" in mem["detail"].lower(), mem
    assert res["ready"] is False


def test_readiness_still_reports_wedged_for_untracked_raw_lock_hold(tmp_path, monkeypatch):
    from harness import palace_io, readiness

    palace_dir = _make_palace_dir(tmp_path)
    monkeypatch.setattr(readiness, "_PALACE_LOCK_PROBE_TIMEOUT", 0.15, raising=False)

    held = threading.Event()
    release = threading.Event()

    def raw_holder():
        with palace_io.LOCK:
            held.set()
            release.wait(10)

    t = threading.Thread(target=raw_holder, daemon=True)
    t.start()
    assert held.wait(5)

    try:
        res = _run_readiness(readiness, palace_dir)
    finally:
        release.set()
        t.join(5)

    mem = res["checks"][0]
    assert mem["name"] == "memory"
    assert mem["ok"] is False
    assert "wedged" in mem["detail"].lower()
    assert res["ready"] is False
