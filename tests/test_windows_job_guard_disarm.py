"""Acceptance tests for the _WindowsJobGuard fix (kin letters 1802fbf3 & 6854d402):

1. Normal completion of `_run_shell_blocking_windows` (when `proc.communicate`
   returns without `TimeoutExpired`):
   - `job_guard.disarm()` is called (or `__exit__` on normal completion without
     timeout disarms the job).
   - `SetInformationJobObject` is called with `LimitFlags = 0` to clear
     `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` (0x2000) before `CloseHandle`.
   - `TerminateJobObject` is NOT called on normal completion, so deliberately
     detached processes (`Start-Process`, `start "" /b`, background servers)
     survive after `run_shell` returns.
2. Initial Job Object configuration includes `JOB_OBJECT_LIMIT_BREAKAWAY_OK`
   (0x0800) alongside `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` (0x2000) so processes
   spawned with `CREATE_BREAKAWAY_FROM_JOB` are permitted while the job is active.
3. Timeout / abnormal exit path:
   - When `proc.communicate` raises `subprocess.TimeoutExpired` (or an unhandled
     exception exits `_WindowsJobGuard` without `disarm()`), `TerminateJobObject`
     IS called before `CloseHandle`, killing the entire runaway/pipe-hostage tree.
"""
from __future__ import annotations

import ctypes
import subprocess
from unittest.mock import MagicMock

import pytest

from harness import tools


class _FakeKernel32:
    """Spy on Win32 Job Object calls across Linux and Windows test hosts."""

    def __init__(self, job_handle: int = 0xBEEF, proc_handle: int = 0xCAFE):
        self.job_handle = job_handle
        self.proc_handle = proc_handle
        self.calls: list[tuple] = []
        self.limit_flags_history: list[int] = []

        self.CreateJobObjectW = MagicMock(side_effect=self._create_job)
        self.CreateJobObjectW.restype = ctypes.c_void_p
        self.SetInformationJobObject = MagicMock(side_effect=self._set_info)
        self.OpenProcess = MagicMock(side_effect=self._open_process)
        self.AssignProcessToJobObject = MagicMock(side_effect=self._assign)
        self.TerminateJobObject = MagicMock(side_effect=self._terminate)
        self.CloseHandle = MagicMock(side_effect=self._close)

    def _create_job(self, sec, name):
        self.calls.append(("CreateJobObjectW",))
        return self.job_handle

    def _set_info(self, job, info_class, info_ptr, size):
        # Extract BasicLimitInformation.LimitFlags from the struct pointer
        # BasicLimitInformation has two int64s (16 bytes) before uint32 LimitFlags.
        raw = ctypes.string_at(info_ptr, size)
        limit_flags = int.from_bytes(raw[16:20], byteorder="little", signed=False)
        self.limit_flags_history.append(limit_flags)
        self.calls.append(("SetInformationJobObject", limit_flags))
        return 1

    def _open_process(self, access, inherit, pid):
        self.calls.append(("OpenProcess", pid))
        return self.proc_handle

    def _assign(self, job, proc):
        self.calls.append(("AssignProcessToJobObject",))
        return 1

    def _terminate(self, job, exit_code):
        self.calls.append(("TerminateJobObject", exit_code))
        return 1

    def _close(self, handle):
        self.calls.append(("CloseHandle",))
        return 1


def _install_fake_nt(monkeypatch) -> _FakeKernel32:
    fake_k32 = _FakeKernel32()
    monkeypatch.setattr(tools.os, "name", "nt", raising=False)
    fake_windll = MagicMock()
    fake_windll.kernel32 = fake_k32
    monkeypatch.setattr(ctypes, "windll", fake_windll, raising=False)
    return fake_k32


def test_job_guard_disarm_clears_kill_on_close_and_skips_terminate(monkeypatch):
    """When `disarm()` is called before exiting `_WindowsJobGuard`, it must:
    1. Configure initial LimitFlags with KILL_ON_JOB_CLOSE (0x2000) (and BREAKAWAY_OK 0x0800).
    2. On `disarm()` / `__exit__`, call `SetInformationJobObject` with `LimitFlags = 0`.
    3. Call `CloseHandle` WITHOUT calling `TerminateJobObject`."""
    fake_k32 = _install_fake_nt(monkeypatch)

    with tools._WindowsJobGuard() as guard:
        guard.assign(4242)
        assert hasattr(guard, "disarm"), "_WindowsJobGuard must expose disarm() for normal completion"
        guard.disarm()

    assert len(fake_k32.limit_flags_history) >= 2
    initial_flags = fake_k32.limit_flags_history[0]
    assert initial_flags & 0x2000, "Initial LimitFlags must include JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE (0x2000)"
    assert initial_flags & 0x0800, "Initial LimitFlags must include JOB_OBJECT_LIMIT_BREAKAWAY_OK (0x0800)"
    assert fake_k32.limit_flags_history[-1] == 0, (
        "disarm() must call SetInformationJobObject with LimitFlags=0 before CloseHandle"
    )
    assert fake_k32.TerminateJobObject.call_count == 0, (
        "TerminateJobObject must NOT be called when the guard was disarmed on normal completion"
    )
    assert fake_k32.CloseHandle.call_count >= 2  # process handle + job handle


def test_job_guard_terminates_when_not_disarmed(monkeypatch):
    """When `_WindowsJobGuard` exits without `disarm()` (timeout or exception),
    `TerminateJobObject` MUST be called to reap the process tree."""
    fake_k32 = _install_fake_nt(monkeypatch)

    with tools._WindowsJobGuard() as guard:
        guard.assign(9999)
        # Simulate timeout path: guard.disarm() is NOT called

    assert fake_k32.TerminateJobObject.call_count == 1
    assert fake_k32.CloseHandle.call_count >= 2


def test_run_shell_blocking_windows_disarms_on_normal_exit_and_terminates_on_timeout(monkeypatch, tmp_path):
    """`_run_shell_blocking_windows` must disarm `_WindowsJobGuard` when
    `proc.communicate()` succeeds normally, and must terminate the Job Object
    when `proc.communicate()` raises `subprocess.TimeoutExpired`."""
    fake_k32 = _install_fake_nt(monkeypatch)

    # Ensure STARTUPINFO exists even on Linux test hosts
    if not hasattr(subprocess, "STARTUPINFO"):
        class _FakeSI:
            dwFlags = 0
            wShowWindow = 0
        monkeypatch.setattr(subprocess, "STARTUPINFO", _FakeSI, raising=False)
        monkeypatch.setattr(subprocess, "STARTF_USESHOWWINDOW", 1, raising=False)

    # 1. Normal completion path
    fake_proc_ok = MagicMock()
    fake_proc_ok.pid = 1111
    fake_proc_ok.returncode = 0
    fake_proc_ok.communicate.return_value = (b"hello world\n", b"")
    monkeypatch.setattr(subprocess, "Popen", MagicMock(return_value=fake_proc_ok))

    out = tools._run_shell_blocking_windows("echo hello world", cwd=str(tmp_path), timeout=30)
    assert "hello world" in out
    assert fake_k32.TerminateJobObject.call_count == 0, (
        "_run_shell_blocking_windows must NOT call TerminateJobObject when communicate() returns normally"
    )
    assert fake_k32.limit_flags_history[-1] == 0, (
        "_run_shell_blocking_windows must disarm LimitFlags=0 on normal completion"
    )

    # 2. Timeout path
    fake_k32_timeout = _install_fake_nt(monkeypatch)
    fake_proc_to = MagicMock()
    fake_proc_to.pid = 2222
    fake_proc_to.returncode = 1
    fake_proc_to.communicate.side_effect = [
        subprocess.TimeoutExpired(cmd="hang", timeout=10),
        (b"", b""),
    ]
    monkeypatch.setattr(subprocess, "Popen", MagicMock(return_value=fake_proc_to))
    monkeypatch.setattr(subprocess, "run", MagicMock())

    out_to = tools._run_shell_blocking_windows("hang", cwd=str(tmp_path), timeout=10)
    assert "timed out" in out_to.lower()
    assert fake_k32_timeout.TerminateJobObject.call_count == 1, (
        "_run_shell_blocking_windows MUST call TerminateJobObject when communicate() times out"
    )
