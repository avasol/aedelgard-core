"""Acceptance tests for Windows palace lock probe and lock-holder parsing.

Verifies:
1. _lock_holder_diag parses both mempalace's '\\x00<pid> <exe>' format and 'PID <n> (<cmd>)'.
2. Unparseable lock-file text yields holder_pid=None and holder_alive=None (unknown, not True).
3. On Windows (no fcntl), probe_mine_lock uses non-blocking msvcrt.locking when available
   and ignores a leftover lock file naming this body's own PID while _MINE_GATE is free.
4. On Windows, an actively held foreign lock returns a MineDiagnosis naming that PID,
   while an unlocked file (or unparseable file without an active OS lock) returns None.
5. MineDiagnosis.human() distinguishes this body's own PID from foreign and exited holders.
"""
from __future__ import annotations

import builtins
import hashlib
import os
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import palace_mine_guard as mine_guard  # noqa: E402


def _lock_path_for(palace_path: Path, lock_dir: Path) -> Path:
    resolved = os.path.realpath(os.path.expanduser(str(palace_path)))
    key = hashlib.sha256(os.path.normcase(resolved).encode()).hexdigest()[:16]
    return lock_dir / f"mine_palace_{key}.lock"


def _block_fcntl(monkeypatch, fake_msvcrt=None):
    """Simulate a Windows runtime where fcntl cannot be imported."""
    real_import = builtins.__import__

    def _fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "fcntl":
            raise ImportError("No module named 'fcntl'")
        if name == "msvcrt":
            if fake_msvcrt is not None:
                return fake_msvcrt
            raise ImportError("No module named 'msvcrt'")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", _fake_import)


def test_lock_holder_diag_parses_mempalace_nul_pid_exe_format(tmp_path):
    lock = tmp_path / "mine_palace_test.lock"
    lock.write_bytes(b"\x0019844 C:\\Program Files\\Aedelgard\\aedelgard-body.exe\n")
    diag = mine_guard._lock_holder_diag(lock)
    assert diag.holder_pid == 19844
    assert diag.holder_cmd is not None and "aedelgard-body.exe" in diag.holder_cmd


def test_lock_holder_diag_still_parses_pid_parens_format(tmp_path):
    lock = tmp_path / "mine_palace_test.lock"
    lock.write_text("PID 424242 (mempalace mine)\n", encoding="utf-8")
    diag = mine_guard._lock_holder_diag(lock)
    assert diag.holder_pid == 424242
    assert diag.holder_cmd == "mempalace mine"


def test_lock_holder_diag_unparseable_holder_is_unknown_not_alive(tmp_path):
    lock = tmp_path / "mine_palace_test.lock"
    lock.write_text("corrupt-header-without-pid", encoding="utf-8")
    diag = mine_guard._lock_holder_diag(lock)
    assert diag.holder_pid is None
    assert diag.holder_alive is None


def test_windows_branch_ignores_own_pid_when_mine_gate_free(tmp_path, monkeypatch):
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir()
    lock_file = _lock_path_for(palace_dir, lock_dir)
    lock_file.write_bytes(f"\x00{os.getpid()} C:\\Program Files\\Aedelgard\\aedelgard-body.exe".encode("utf-8"))

    _block_fcntl(monkeypatch, fake_msvcrt=None)
    monkeypatch.setattr(mine_guard, "_MINE_GATE", None)

    assert mine_guard.probe_mine_lock(str(palace_dir), lock_dir=lock_dir) is None


def test_windows_branch_detects_msvcrt_locked_foreign_pid(tmp_path, monkeypatch):
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir()
    lock_file = _lock_path_for(palace_dir, lock_dir)
    foreign_pid = os.getpid() + 50000
    lock_file.write_bytes(f"\x00{foreign_pid} C:\\tools\\other-miner.exe".encode("utf-8"))

    fake_msvcrt = types.SimpleNamespace(LK_NBLCK=2, LK_UNLCK=0)

    def _locking(fd, mode, nbytes):
        if mode == fake_msvcrt.LK_NBLCK:
            raise OSError("Permission denied")

    fake_msvcrt.locking = _locking
    _block_fcntl(monkeypatch, fake_msvcrt=fake_msvcrt)
    monkeypatch.setattr(mine_guard, "pid_alive", lambda pid: pid == foreign_pid)
    monkeypatch.setattr(mine_guard, "_MINE_GATE", None)

    diag = mine_guard.probe_mine_lock(str(palace_dir), lock_dir=lock_dir)
    assert diag is not None
    assert diag.kind == "lock"
    assert diag.holder_pid == foreign_pid
    assert diag.holder_cmd is not None and "other-miner.exe" in diag.holder_cmd
    assert f"PID {foreign_pid}" in diag.human()


def test_windows_branch_returns_none_when_msvcrt_lock_succeeds(tmp_path, monkeypatch):
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir()
    lock_file = _lock_path_for(palace_dir, lock_dir)
    foreign_pid = os.getpid() + 50001
    lock_file.write_bytes(f"\x00{foreign_pid} C:\\tools\\stale-miner.exe".encode("utf-8"))

    calls = []
    fake_msvcrt = types.SimpleNamespace(LK_NBLCK=2, LK_UNLCK=0)

    def _locking(fd, mode, nbytes):
        calls.append((mode, nbytes))

    fake_msvcrt.locking = _locking
    _block_fcntl(monkeypatch, fake_msvcrt=fake_msvcrt)
    monkeypatch.setattr(mine_guard, "pid_alive", lambda pid: True)
    monkeypatch.setattr(mine_guard, "_MINE_GATE", None)

    assert mine_guard.probe_mine_lock(str(palace_dir), lock_dir=lock_dir) is None
    assert (fake_msvcrt.LK_NBLCK, 1) in calls
    assert (fake_msvcrt.LK_UNLCK, 1) in calls


def test_windows_branch_returns_none_for_unparseable_file_without_msvcrt(tmp_path, monkeypatch):
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir()
    lock_file = _lock_path_for(palace_dir, lock_dir)
    lock_file.write_text("unreadable-content", encoding="utf-8")

    _block_fcntl(monkeypatch, fake_msvcrt=None)
    monkeypatch.setattr(mine_guard, "_MINE_GATE", None)

    assert mine_guard.probe_mine_lock(str(palace_dir), lock_dir=lock_dir) is None


def test_human_wording_for_self_pid_and_exited_pid():
    self_diag = mine_guard.MineDiagnosis(
        kind="lock",
        holder_pid=os.getpid(),
        holder_alive=True,
        detail="this process is already mining (mine gate held)",
    )
    assert "this body" in self_diag.human()
    assert str(os.getpid()) in self_diag.human()

    exited_diag = mine_guard.MineDiagnosis(
        kind="lock",
        holder_pid=999999,
        holder_cmd="miner.exe",
        holder_alive=False,
    )
    assert "PID 999999" in exited_diag.human()
    assert "exited" in exited_diag.human()


def test_windows_readonly_lock_file_does_not_call_msvcrt_locking_on_rb_handle(tmp_path, monkeypatch):
    """If open(lock, 'r+b') fails with PermissionError on Windows, do NOT fall back to
    calling msvcrt.locking() on a read-only 'rb' handle (which always raises EACCES and
    falsely reports busy). Stale/exited or self-PID lock files must return None."""
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir()
    lock_file = _lock_path_for(palace_dir, lock_dir)
    lock_file.write_bytes(b"\x00999999 aedelgard-body.exe\n")

    fake_msvcrt = types.SimpleNamespace(LK_NBLCK=2, LK_UNLCK=0)
    locking_called = []

    def _forbid_locking(fd, mode, nbytes):
        locking_called.append((fd, mode, nbytes))
        raise OSError("EACCES on read-only handle")

    fake_msvcrt.locking = _forbid_locking
    _block_fcntl(monkeypatch, fake_msvcrt=fake_msvcrt)
    monkeypatch.setattr(mine_guard, "pid_alive", lambda pid: False)
    monkeypatch.setattr(mine_guard, "_MINE_GATE", None)

    real_open = builtins.open

    def _deny_rwb(path, mode="r", *args, **kwargs):
        if Path(path) == lock_file and mode == "r+b":
            raise PermissionError("read-only lock file")
        return real_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _deny_rwb)

    assert mine_guard.probe_mine_lock(str(palace_dir), lock_dir=lock_dir) is None
    assert locking_called == []


def test_windows_unwritable_lock_file_with_live_foreign_pid_reports_busy(tmp_path, monkeypatch):
    """If open(lock, 'r+b') fails with PermissionError and the lock file names a LIVE
    foreign PID, probe_mine_lock must still report that live foreign holder."""
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir()
    lock_file = _lock_path_for(palace_dir, lock_dir)
    foreign_pid = os.getpid() + 4242
    lock_file.write_bytes(f"\x00{foreign_pid} other-body.exe\n".encode())

    fake_msvcrt = types.SimpleNamespace(LK_NBLCK=2, LK_UNLCK=0)
    fake_msvcrt.locking = lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not call locking on rb"))
    _block_fcntl(monkeypatch, fake_msvcrt=fake_msvcrt)
    monkeypatch.setattr(mine_guard, "pid_alive", lambda pid: pid == foreign_pid)
    monkeypatch.setattr(mine_guard, "_MINE_GATE", None)

    real_open = builtins.open

    def _deny_rwb(path, mode="r", *args, **kwargs):
        if Path(path) == lock_file and mode == "r+b":
            raise PermissionError("sharing violation")
        return real_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _deny_rwb)

    diag = mine_guard.probe_mine_lock(str(palace_dir), lock_dir=lock_dir)
    assert diag is not None
    assert diag.holder_pid == foreign_pid
    assert diag.holder_alive is True

