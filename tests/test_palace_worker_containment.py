"""No memory timeout may leave a writer inside the GUI process."""
import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from harness import palace


def test_mine_never_uses_inprocess_direct_or_fallback(monkeypatch):
    direct = AsyncMock(side_effect=AssertionError('in-process mining forbidden'))
    monkeypatch.setattr(palace, '_run_mempalace_direct', direct)
    monkeypatch.setattr(palace, '_mempalace_worker_command', lambda: [sys.executable, '-c',
        'import json,sys; r=json.load(sys.stdin); print(r["args"][0]); print(r["palace"])'], raising=False)
    rc, out, err = asyncio.run(palace._run_mempalace(['mine', '/unused'], 3))
    assert rc == 0 and 'mine' in out and os.environ['MEMPALACE_PATH'] in out
    direct.assert_not_called()


def _write_pid_script(pidfile: Path) -> str:
    tmp = str(pidfile) + '.tmp'
    return (
        f'import os,time,pathlib; '
        f'pathlib.Path({tmp!r}).write_text(str(os.getpid())); '
        f'os.replace({tmp!r}, {str(pidfile)!r}); '
        f'time.sleep(60)'
    )


def test_timeout_reaps_child_and_does_not_fallback(monkeypatch, tmp_path):
    pidfile = tmp_path / 'pid'
    monkeypatch.setattr(palace, '_mempalace_worker_command', lambda: [sys.executable, '-c', _write_pid_script(pidfile)], raising=False)
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(palace._run_mempalace(['mine', '/unused'], 0.5))
    assert pidfile.exists()
    if os.name != 'nt':
        with pytest.raises(ProcessLookupError):
            os.kill(int(pidfile.read_text().strip()), 0)


def test_cancellation_reaps_child(monkeypatch, tmp_path):
    pidfile = tmp_path / 'pid'
    monkeypatch.setattr(palace, '_mempalace_worker_command', lambda: [sys.executable, '-c', _write_pid_script(pidfile)], raising=False)
    async def run():
        task = asyncio.create_task(palace._run_mempalace(['mine', '/unused'], 10))
        for _ in range(500):
            if pidfile.exists() and pidfile.read_text().strip().isdigit():
                break
            await asyncio.sleep(.01)
        assert pidfile.exists() and pidfile.read_text().strip().isdigit()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(run())
    if os.name != 'nt':
        with pytest.raises(ProcessLookupError):
            os.kill(int(pidfile.read_text().strip()), 0)


def test_frozen_worker_uses_existing_shell_script_mode(monkeypatch):
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    command = palace._mempalace_worker_command()
    assert command[0] == sys.executable
    assert command[1] == '--run-mcp'
    assert Path(command[2]).is_dir()
    assert Path(command[3]).is_file()


def test_source_worker_is_python_script(monkeypatch):
    monkeypatch.delattr(sys, 'frozen', raising=False)
    command = palace._mempalace_worker_command()
    assert command[0] == sys.executable
    assert Path(command[-1]).is_file()


def test_worker_cli_receives_explicit_palace(monkeypatch):
    from harness import palace_worker
    seen = []
    import types
    monkeypatch.setitem(sys.modules, 'mempalace.cli', types.SimpleNamespace(main=lambda: seen.append(list(sys.argv))))
    palace_worker.run({'args': ['mine', '/batch'], 'palace': '/isolated/palace'})
    assert seen == [['mempalace', '--palace', '/isolated/palace', 'mine', '/batch']]
