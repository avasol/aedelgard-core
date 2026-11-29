"""Acceptance tests for I-066: fast-draw & diary_write probe mine lock before loading HNSW.

Verifies:
1. palace_mine_guard.probe_mine_lock detects an active in-process _MINE_GATE lock.
2. palace_mine_guard.probe_mine_lock detects an active POSIX flock on the exact
   mine_palace_<sha256[:16]>.lock file and returns None when unlocked or absent.
3. palace.add_drawer defers immediately to the unmined queue WITHOUT calling
   mempalace.palace.get_collection() when probe_mine_lock reports an active miner.
4. palace.diary_write defers immediately to the unmined queue WITHOUT calling
   mempalace.mcp_server.tool_diary_write() when probe_mine_lock reports an active miner.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import palace as palace_mod  # noqa: E402
from harness import palace_mine_guard as mine_guard  # noqa: E402


def _lock_path_for(palace_path: Path, lock_dir: Path) -> Path:
    resolved = os.path.realpath(os.path.expanduser(str(palace_path)))
    key = hashlib.sha256(os.path.normcase(resolved).encode()).hexdigest()[:16]
    return lock_dir / f"mine_palace_{key}.lock"


def test_probe_mine_lock_returns_none_when_idle(tmp_path):
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir()
    assert mine_guard.probe_mine_lock(str(palace_dir), lock_dir=lock_dir) is None


def test_probe_mine_lock_detects_in_process_mine_gate(tmp_path):
    async def _run():
        gate = mine_guard._gate()
        async with gate:
            diag = mine_guard.probe_mine_lock(str(tmp_path / "palace"), lock_dir=tmp_path / "locks")
            assert diag is not None
            assert diag.kind == "lock"
        # After release, idle again
        assert mine_guard.probe_mine_lock(str(tmp_path / "palace"), lock_dir=tmp_path / "locks") is None

    asyncio.run(_run())


@pytest.mark.skipif(os.name == "nt", reason="POSIX flock probe test")
def test_probe_mine_lock_detects_active_posix_flock(tmp_path):
    import fcntl

    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir()
    lock_file = _lock_path_for(palace_dir, lock_dir)
    lock_file.write_text("PID 424242 (python3 palace_worker.py)", encoding="utf-8")

    with open(lock_file, "r+b") as holder:
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            diag = mine_guard.probe_mine_lock(str(palace_dir), lock_dir=lock_dir)
            assert diag is not None
            assert diag.kind == "lock"
            assert diag.holder_pid == 424242
        finally:
            fcntl.flock(holder.fileno(), fcntl.LOCK_UN)

    # Once released, probe returns None
    assert mine_guard.probe_mine_lock(str(palace_dir), lock_dir=lock_dir) is None


def test_add_drawer_defers_before_get_collection_when_lock_active(tmp_path, monkeypatch):
    archive_root = tmp_path / "archive"
    archive_root.mkdir()
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()

    monkeypatch.setattr(palace_mod, "_archive_root", lambda: archive_root)
    monkeypatch.setattr(palace_mod, "_palace_path", lambda: str(palace_dir))
    monkeypatch.setattr(
        mine_guard,
        "probe_mine_lock",
        lambda palace_path=None, **kw: mine_guard.MineDiagnosis(
            kind="lock",
            holder_pid=99999,
            holder_cmd="palace_worker.py",
            holder_alive=True,
            waited_sec=0.0,
            detail="palace lock held by PID 99999",
        ),
    )

    # Poison mempalace.palace.get_collection so any call fails the test immediately
    import types
    fake_mp = types.ModuleType("mempalace")
    fake_mp_palace = types.ModuleType("mempalace.palace")

    def _boom(*args, **kwargs):
        raise AssertionError("get_collection must NOT be called while mine lock is held")

    fake_mp_palace.get_collection = _boom
    fake_mp.palace = fake_mp_palace
    monkeypatch.setitem(sys.modules, "mempalace", fake_mp)
    monkeypatch.setitem(sys.modules, "mempalace.palace", fake_mp_palace)

    result = asyncio.run(
        palace_mod.add_drawer(
            content="Operator verified lock probe defers without loading duplicate HNSW.",
            wing="agent",
            topic="lock-probe-test",
        )
    )
    assert "mine deferred" in result
    assert "queued for automatic retry" in result
    q = mine_guard.load_queue(archive_root)
    assert len(q) == 1
    assert q[0]["wing"] == "agent"


def test_diary_write_defers_before_tool_diary_write_when_lock_active(tmp_path, monkeypatch):
    archive_root = tmp_path / "archive"
    archive_root.mkdir()
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()

    monkeypatch.setattr(palace_mod, "_archive_root", lambda: archive_root)
    monkeypatch.setattr(palace_mod, "_palace_path", lambda: str(palace_dir))
    monkeypatch.setattr(
        mine_guard,
        "probe_mine_lock",
        lambda palace_path=None, **kw: mine_guard.MineDiagnosis(
            kind="lock",
            holder_pid=88888,
            holder_cmd="palace_worker.py",
            holder_alive=True,
            waited_sec=0.0,
            detail="palace lock held by PID 88888",
        ),
    )

    # Poison mempalace.mcp_server.tool_diary_write so any call fails the test immediately
    import types
    fake_mp = types.ModuleType("mempalace")
    fake_mcp = types.ModuleType("mempalace.mcp_server")

    def _boom(*args, **kwargs):
        raise AssertionError("tool_diary_write must NOT be called while mine lock is held")

    fake_mcp.tool_diary_write = _boom
    fake_mp.mcp_server = fake_mcp
    monkeypatch.setitem(sys.modules, "mempalace", fake_mp)
    monkeypatch.setitem(sys.modules, "mempalace.mcp_server", fake_mcp)

    result = palace_mod.diary_write(
        entry="Evening reflection recorded safely while miner runs.",
        topic="reflection",
        agent_name="agent",
    )
    assert "deferred" in result.lower()
    assert "queued for automatic retry" in result
    q = mine_guard.load_queue(archive_root)
    assert len(q) == 1
    batch_dir = Path(q[0]["batch_dir"])
    assert batch_dir.is_dir()
    md_files = list(batch_dir.rglob("*.md"))
    assert len(md_files) == 1
    assert "Evening reflection recorded safely" in md_files[0].read_text(encoding="utf-8")
