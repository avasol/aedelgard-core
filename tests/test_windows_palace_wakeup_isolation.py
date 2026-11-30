"""Acceptance tests for isolating refresh_wake_up_cache() from in-process HNSW freezes.

Verifies:
1. On Windows (sys.platform == "win32"), refresh_wake_up_cache() routes directly
   through the palace_worker subprocess (_run_mempalace) and never opens
   MemoryStack in-process (_run_mempalace_direct), so a native HNSW/Chroma
   stall cannot hold the main body's GIL or freeze the systray.
2. On any platform, refresh_wake_up_cache(prefer_worker=True) routes directly
   through _run_mempalace without calling _run_mempalace_direct.
3. mine_batch_dir() schedules refresh_wake_up_cache(prefer_worker=True) after a
   subprocess mine completes so post-mine cache refreshes never open a
   cross-process-mutated Chroma/HNSW segment in-process.
4. On POSIX (non-win32), default refresh_wake_up_cache() still uses the
   in-process fast path (_run_mempalace_direct) first.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import palace  # noqa: E402


def _run(coro):
    return asyncio.run(coro)


def test_refresh_wake_up_cache_uses_worker_on_windows(monkeypatch, tmp_path):
    """On win32, refresh_wake_up_cache() must use _run_mempalace, never _run_mempalace_direct."""
    wake_file = tmp_path / "wake_up.md"
    monkeypatch.setattr(palace, "_wake_up_file", lambda: wake_file)
    monkeypatch.setattr(sys, "platform", "win32")

    direct_calls = []
    async def _forbid_direct(args, timeout):
        direct_calls.append(list(args))
        raise AssertionError("in-process _run_mempalace_direct must not run on win32")

    worker_calls = []
    async def _fake_worker(args, timeout):
        worker_calls.append((list(args), timeout))
        return (0, "## L0\nworker wake-up", "")

    monkeypatch.setattr(palace, "_run_mempalace_direct", _forbid_direct)
    monkeypatch.setattr(palace, "_run_mempalace", _fake_worker)

    ok = _run(palace.refresh_wake_up_cache())
    assert ok is True
    assert direct_calls == []
    assert worker_calls == [(["wake-up"], palace.WAKE_UP_TIMEOUT_SEC)]
    assert wake_file.read_text(encoding="utf-8") == "## L0\nworker wake-up"


def test_refresh_wake_up_cache_prefer_worker_bypasses_in_process(monkeypatch, tmp_path):
    """prefer_worker=True must route to _run_mempalace on any platform."""
    wake_file = tmp_path / "wake_up.md"
    monkeypatch.setattr(palace, "_wake_up_file", lambda: wake_file)
    monkeypatch.setattr(sys, "platform", "linux")

    direct_calls = []
    async def _forbid_direct(args, timeout):
        direct_calls.append(list(args))
        raise AssertionError("in-process _run_mempalace_direct must not run when prefer_worker=True")

    worker_calls = []
    async def _fake_worker(args, timeout):
        worker_calls.append(list(args))
        return (0, "## L0\npost-mine worker wake-up", "")

    monkeypatch.setattr(palace, "_run_mempalace_direct", _forbid_direct)
    monkeypatch.setattr(palace, "_run_mempalace", _fake_worker)

    ok = _run(palace.refresh_wake_up_cache(prefer_worker=True))
    assert ok is True
    assert direct_calls == []
    assert worker_calls == [["wake-up"]]
    assert wake_file.read_text(encoding="utf-8") == "## L0\npost-mine worker wake-up"


def test_mine_batch_dir_schedules_refresh_with_prefer_worker(monkeypatch, tmp_path):
    """After a subprocess mine succeeds, mine_batch_dir schedules worker-isolated refresh."""
    batch_dir = tmp_path / "batch"
    batch_dir.mkdir()
    (batch_dir / "note.md").write_text("hello", encoding="utf-8")

    monkeypatch.setattr(palace, "_archive_root", lambda: tmp_path)
    monkeypatch.setattr(palace, "_palace_path", lambda: str(tmp_path / "palace"))

    async def _fake_run_mempalace(args, timeout):
        return (0, "ok", "")

    monkeypatch.setattr(palace, "_run_mempalace", _fake_run_mempalace)
    monkeypatch.setattr(palace, "_stamp_corridor_for_batch", lambda *a, **kw: 0)
    monkeypatch.setattr(palace, "_prune_stale_chroma_locks", lambda *a, **kw: None)

    recorded = []
    async def _fake_refresh(*, prefer_worker: bool = False):
        recorded.append(prefer_worker)
        return True

    monkeypatch.setattr(palace, "refresh_wake_up_cache", _fake_refresh)

    async def _drive():
        ok = await palace.mine_batch_dir(batch_dir)
        await asyncio.sleep(0)
        return ok

    assert _run(_drive()) is True
    assert recorded == [True]


def test_refresh_wake_up_cache_posix_default_stays_in_process(monkeypatch, tmp_path):
    """On POSIX with default prefer_worker=False, the in-process fast path stays intact."""
    wake_file = tmp_path / "wake_up.md"
    monkeypatch.setattr(palace, "_wake_up_file", lambda: wake_file)
    monkeypatch.setattr(sys, "platform", "linux")

    direct_calls = []
    async def _fake_direct(args, timeout):
        direct_calls.append(list(args))
        return (0, "## L0\nfast direct", "")

    async def _forbid_worker(args, timeout):
        raise AssertionError("worker should not be called on POSIX default when direct succeeds")

    monkeypatch.setattr(palace, "_run_mempalace_direct", _fake_direct)
    monkeypatch.setattr(palace, "_run_mempalace", _forbid_worker)

    ok = _run(palace.refresh_wake_up_cache())
    assert ok is True
    assert direct_calls == [["wake-up"]]
    assert wake_file.read_text(encoding="utf-8") == "## L0\nfast direct"
