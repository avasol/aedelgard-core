"""Acceptance tests for docs/SPEC_palace_lock_safety.md.

Guards all four Palace lock-safety invariants:
  1. Single-client invariant + locked _refresh_chroma_view()
  2. Readiness detects MemPalace 3.12 mine_palace_*.lock and degrades on wedged palace_io.LOCK
  3. /api/palace-stats runs filesystem os.walk outside palace_io.LOCK while keeping SQLite locked
  4. add_drawer() fast-draw TimeoutError defers to unmined_queue instead of spawning mine_batch_dir
"""
from __future__ import annotations

import asyncio
import fcntl
import inspect
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


# ── Part 0: Unify mempalace 3.12 palace_db_lock with palace_io.LOCK ─────────


def test_palace_db_lock_unified_with_palace_io_lock(tmp_path):
    """install_chroma_lock() must unify MemPalace 3.12's palace_db_lock with
    palace_io.LOCK so AB/BA lock-order inversion cannot occur."""
    _inproc = pytest.importorskip("mempalace.backends._inproc_sqlite")
    from harness import palace_io

    palace_io.install_chroma_lock()
    db_path = tmp_path / "chroma.sqlite3"
    assert _inproc.palace_db_lock(str(db_path)) is palace_io.LOCK


def test_no_abba_deadlock_between_palace_io_lock_and_palace_db_lock(tmp_path):
    """Thread A (palace_io.LOCK -> palace_db_lock, like readiness/_client) and
    Thread B (palace_db_lock -> palace_io.LOCK, like _stamp_corridor_for_batch
    -> ChromaCollection.update) must never deadlock.

    Runs in a subprocess with a hard timeout so a regression fails cleanly
    instead of holding palace_io.LOCK and wedging subsequent tests.
    """
    pytest.importorskip("mempalace.backends._inproc_sqlite")
    import subprocess

    db_path = str(tmp_path / "chroma.sqlite3")
    script = f"""
import sys, threading, time
sys.path.insert(0, {str(ROOT)!r})
from harness import palace_io
from mempalace.backends import _inproc_sqlite
palace_io.install_chroma_lock()
db_path = {db_path!r}
barrier = threading.Barrier(2)
errors = []

def thread_a():
    try:
        for _ in range(40):
            barrier.wait(timeout=2)
            with palace_io.LOCK:
                time.sleep(0.001)
                with _inproc_sqlite.palace_db_lock(db_path):
                    pass
    except BaseException as exc:
        errors.append(repr(exc))

def thread_b():
    try:
        for _ in range(40):
            barrier.wait(timeout=2)
            with _inproc_sqlite.palace_db_lock(db_path):
                time.sleep(0.001)
                with palace_io.LOCK:
                    pass
    except BaseException as exc:
        errors.append(repr(exc))

ta = threading.Thread(target=thread_a, daemon=True)
tb = threading.Thread(target=thread_b, daemon=True)
ta.start(); tb.start()
ta.join(timeout=6); tb.join(timeout=6)
if ta.is_alive() or tb.is_alive():
    print("DEADLOCK")
    sys.exit(2)
if errors:
    print("ERRORS:", errors)
    sys.exit(3)
print("OK")
"""
    try:
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=12,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("AB/BA deadlock between palace_io.LOCK and mempalace palace_db_lock (subprocess timed out)")
    assert proc.returncode == 0 and "OK" in proc.stdout, (
        f"AB/BA lock-order test failed (rc={proc.returncode}): {proc.stdout} {proc.stderr}"
    )


# ── Part 1: Single-client invariant & locked _refresh_chroma_view ────────────


def test_refresh_chroma_view_holds_palace_io_lock(monkeypatch):
    """_refresh_chroma_view() must acquire palace_io.LOCK so cache clears cannot
    race an in-flight Chroma call and spawn a second System/HNSW handle."""
    from harness import palace as hp
    from harness import palace_io

    held = threading.Event()
    release = threading.Event()
    done = threading.Event()
    errors: list[BaseException] = []

    def holder():
        with palace_io.LOCK:
            held.set()
            release.wait(10)

    def worker():
        try:
            hp._refresh_chroma_view()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            done.set()

    h = threading.Thread(target=holder, daemon=True)
    h.start()
    assert held.wait(5)
    w = threading.Thread(target=worker, daemon=True)
    w.start()
    finished_while_locked = done.wait(0.35)
    release.set()
    h.join(5)
    assert done.wait(5), "_refresh_chroma_view never finished after lock release"
    assert not errors, f"_refresh_chroma_view raised: {errors[0]!r}"
    assert not finished_while_locked, (
        "_refresh_chroma_view ran without waiting for palace_io.LOCK"
    )


def test_shared_chroma_backend_memoizes_fallback_when_default_absent(monkeypatch):
    """When mempalace.palace._DEFAULT_BACKEND is absent/None, repeated calls to
    _shared_chroma_backend() must return the SAME memoized ChromaBackend instance
    rather than constructing a fresh backend per call."""
    from harness import palace as hp
    from mempalace import palace as mp_palace

    monkeypatch.setattr(mp_palace, "_DEFAULT_BACKEND", None, raising=False)
    monkeypatch.setattr(hp, "_FALLBACK_CHROMA_BACKEND", None, raising=False)

    b1 = hp._shared_chroma_backend()
    b2 = hp._shared_chroma_backend()
    assert b1 is b2, (
        "_shared_chroma_backend constructed two separate ChromaBackend instances "
        "when _DEFAULT_BACKEND was absent"
    )


def test_boot_noise_purge_uses_shared_chroma_backend():
    """boot_noise_purge() must obtain its collection via _shared_chroma_backend(),
    never by instantiating a throwaway ChromaBackend()."""
    from harness import palace as hp

    src = inspect.getsource(hp.boot_noise_purge)
    assert "ChromaBackend()" not in src, (
        "boot_noise_purge still constructs a throwaway ChromaBackend()"
    )
    assert "_shared_chroma_backend()" in src, (
        "boot_noise_purge must reuse _shared_chroma_backend()"
    )


# ── Part 2: Readiness mine_palace_*.lock detection & non-blocking lock probe ─


def test_readiness_mine_in_flight_detects_mp312_mine_palace_lock(tmp_path, monkeypatch):
    """_mine_in_flight() must detect MemPalace 3.12's real mine_palace_<hash>.lock
    via palace_mine_guard.probe_mine_lock()."""
    from harness import palace_mine_guard, readiness

    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir()

    # Place a real OS exclusive flock at the exact MemPalace 3.12 lock filename.
    lock_name = f"mine_palace_{palace_mine_guard._palace_key(str(palace_dir))}.lock"
    lock_file = lock_dir / lock_name
    monkeypatch.setattr(
        palace_mine_guard,
        "mine_lock_candidates",
        lambda _p: [lock_file],
    )

    fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Hold the lock from a child process? flock on the same process/different fd
        # still contends on Linux (OFD/BSD flock is per open file description!).
        assert readiness._mine_in_flight(palace_dir) is True, (
            "readiness._mine_in_flight missed an active MemPalace 3.12 mine_palace_*.lock"
        )
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def test_readiness_degrades_promptly_when_palace_lock_is_wedged(tmp_path, monkeypatch):
    """When palace_io.LOCK is held indefinitely by a wedged caller, readiness.check()
    must NOT hang; it must return memory ok=False with a lock-wedged/busy detail."""
    from harness import palace_io, readiness

    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    con = sqlite3.connect(str(palace_dir / "chroma.sqlite3"))
    con.execute("CREATE TABLE embeddings (id TEXT)")
    con.commit()
    con.close()

    monkeypatch.setattr(readiness, "_PALACE_LOCK_PROBE_TIMEOUT", 0.2, raising=False)

    held = threading.Event()
    release = threading.Event()

    def wedge_holder():
        with palace_io.LOCK:
            held.set()
            release.wait(10)

    t = threading.Thread(target=wedge_holder, daemon=True)
    t.start()
    assert held.wait(5)

    try:
        t0 = time.monotonic()
        res = readiness.check(
            palace_path=str(palace_dir),
            palace_off=False,
            scheduler=SimpleNamespace(_loop=SimpleNamespace(is_running=lambda: True)),
            tool_defs=[{}],
            disk_usage=lambda _: SimpleNamespace(
                total=100 << 30, used=40 << 30, free=60 << 30
            ),
        )
        elapsed = time.monotonic() - t0
    finally:
        release.set()
        t.join(5)

    assert elapsed < 2.0, f"readiness.check() hung for {elapsed:.2f}s on wedged LOCK"
    mem = res["checks"][0]
    assert mem["name"] == "memory"
    assert mem["ok"] is False, f"readiness reported memory ok while LOCK was wedged: {mem}"
    assert "lock" in mem["detail"].lower() or "busy" in mem["detail"].lower(), mem
    assert res["ready"] is False


# ── Part 3: /api/palace-stats runs os.walk outside palace_io.LOCK ────────────


def test_palace_stats_does_not_hold_palace_lock_during_os_walk(tmp_path, monkeypatch):
    """/api/palace-stats must hold palace_io.LOCK only for chroma.sqlite3 reads,
    NEVER while running filesystem os.walk over the palace directory."""
    from flask import Flask
    from harness import palace_io
    from tower.app_palace import register_palace_stats

    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    con = sqlite3.connect(str(palace_dir / "chroma.sqlite3"))
    con.execute("CREATE TABLE collections (id TEXT, name TEXT)")
    con.execute("CREATE TABLE segments (id TEXT, collection TEXT, scope TEXT)")
    con.execute("CREATE TABLE embeddings (id TEXT, segment_id TEXT)")
    con.commit()
    con.close()

    monkeypatch.setenv("MEMPALACE_PATH", str(palace_dir))

    lock_held_during_walk: list[bool] = []
    real_walk = os.walk

    def spying_walk(top, *args, **kwargs):
        lock_held_during_walk.append(palace_io.LOCK._is_owned())
        return real_walk(top, *args, **kwargs)

    monkeypatch.setattr(os, "walk", spying_walk)

    app = Flask(__name__)
    register_palace_stats(app)
    resp = app.test_client().get("/api/palace-stats")
    assert resp.status_code == 200
    assert lock_held_during_walk, "expected /api/palace-stats to run os.walk"
    assert not any(lock_held_during_walk), (
        f"palace_io.LOCK was held during os.walk in /api/palace-stats: {lock_held_during_walk}"
    )


# ── Part 4: add_drawer() fast-draw TimeoutError defers instead of racing ─────


def test_add_drawer_fast_draw_timeout_defers_instead_of_spawning_miner(
    tmp_path, monkeypatch
):
    """If the 30s fast-draw wait_for times out, add_drawer() must defer the batch
    to unmined_queue and must NOT call mine_batch_dir() (which would spawn a
    subprocess miner racing the still-running orphan worker thread)."""
    from harness import palace as hp
    from harness import palace_mine_guard as mine_guard

    palace_dir = tmp_path / "palace"
    archive_dir = tmp_path / "archive"
    palace_dir.mkdir()
    archive_dir.mkdir()

    monkeypatch.setenv("MEMPALACE_PATH", str(palace_dir))
    monkeypatch.setattr(hp, "_archive_root", lambda: archive_dir)
    monkeypatch.setattr(mine_guard, "probe_mine_lock", lambda _p: None)

    mine_called: list[bool] = []

    async def _forbid_mine(*args, **kwargs):
        mine_called.append(True)
        return True

    monkeypatch.setattr(hp, "mine_batch_dir", _forbid_mine)

    # Simulate asyncio.wait_for raising TimeoutError on the fast-draw call.
    real_wait_for = asyncio.wait_for

    async def _timeout_wait_for(aw, timeout=None):
        # Close coroutine cleanly so Python doesn't emit a RuntimeWarning.
        if hasattr(aw, "close"):
            aw.close()
        raise asyncio.TimeoutError("fast-draw timed out waiting on palace_io.LOCK")

    monkeypatch.setattr(asyncio, "wait_for", _timeout_wait_for)
    try:
        out = asyncio.run(
            hp.add_drawer("durable test fact", topic="lock-timeout-check")
        )
    finally:
        monkeypatch.setattr(asyncio, "wait_for", real_wait_for)

    assert not mine_called, (
        "add_drawer() spawned mine_batch_dir() after fast-draw TimeoutError, "
        "risking a concurrent subprocess miner racing the orphan thread"
    )
    queued = mine_guard.load_queue(archive_dir)
    assert len(queued) == 1, f"expected 1 deferred batch in unmined_queue, got {queued}"
    assert "queued" in out.lower() or "defer" in out.lower() or "lock" in out.lower(), out


# ── Part 5: Dedicated bounded palace executor (no default-executor starvation) ──


def test_palace_tools_use_dedicated_palace_executor(monkeypatch):
    """Synchronous palace_* tools must run on palace_io's dedicated executor
    (thread name prefix 'palace-io'), not asyncio's default executor."""
    from harness import palace, palace_io, tools

    assert hasattr(palace_io, "get_executor"), "palace_io.get_executor() missing"
    assert hasattr(palace_io, "to_thread"), "palace_io.to_thread() missing"

    seen_threads: list[str] = []

    def _fake_search(**kwargs):
        seen_threads.append(threading.current_thread().name)
        return "ok-search"

    def _fake_taxonomy():
        seen_threads.append(threading.current_thread().name)
        return "ok-taxonomy"

    monkeypatch.setattr(palace, "search", _fake_search)
    monkeypatch.setattr(palace, "taxonomy", _fake_taxonomy)

    async def _run():
        r1 = await tools.execute_tool("palace_search", {"query": "hello"})
        r2 = await tools.execute_tool("palace_taxonomy", {})
        return r1, r2

    r1, r2 = asyncio.run(_run())
    assert r1 == "ok-search"
    assert r2 == "ok-taxonomy"
    assert len(seen_threads) == 2
    assert all(name.startswith("palace-io") for name in seen_threads), (
        f"expected dedicated 'palace-io' threads, got {seen_threads}"
    )


def test_wedged_palace_calls_do_not_starve_default_executor(monkeypatch):
    """Saturating every thread of the dedicated palace executor must NOT starve
    asyncio's default executor (which httpx DNS resolution depends on)."""
    from harness import palace, palace_io, tools

    release = threading.Event()
    max_w = getattr(palace_io, "PALACE_EXECUTOR_MAX_WORKERS", 4)
    default_pool_size = min(32, (os.cpu_count() or 1) + 4)
    n_tasks = max(max_w, default_pool_size)
    entered = 0
    entered_lock = threading.Lock()
    ready_event: asyncio.Event | None = None
    loop_ref: asyncio.AbstractEventLoop | None = None

    def _stuck_search(**kwargs):
        nonlocal entered
        with entered_lock:
            entered += 1
            if entered >= max_w and loop_ref is not None and ready_event is not None:
                loop_ref.call_soon_threadsafe(ready_event.set)
        release.wait(timeout=5.0)
        return "released"

    monkeypatch.setattr(palace, "search", _stuck_search)

    async def _run():
        nonlocal ready_event, loop_ref
        loop_ref = asyncio.get_running_loop()
        ready_event = asyncio.Event()
        tasks = [
            asyncio.create_task(
                tools.execute_tool("palace_search", {"query": f"stuck-{i}"})
            )
            for i in range(n_tasks)
        ]
        await asyncio.wait_for(ready_event.wait(), timeout=3.0)
        # Give any extra tasks a brief moment to claim threads if sharing default pool.
        await asyncio.sleep(0.05)
        # Default executor (used by DNS / httpx) must still answer immediately.
        probe = await asyncio.wait_for(
            loop_ref.run_in_executor(None, lambda: "dns-alive"),
            timeout=1.0,
        )
        release.set()
        await asyncio.gather(*tasks)
        return probe

    try:
        assert asyncio.run(_run()) == "dns-alive"
    finally:
        release.set()
