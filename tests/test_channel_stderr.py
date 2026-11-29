"""docs/SPEC_convoy3.md S1 — a channel's stderr is kept in a rotating log."""
import asyncio
import sys
import time
from pathlib import Path

from harness import channel_host, mcp_host
from harness.channel_host import ProcessChannel
from harness.channel_owners import Owners

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "channel_stderr.py"


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


async def wait_for(pred, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        await asyncio.sleep(0.05)
    return False


class Mind:
    async def respond(self, content, channel_id):
        return "ok"


def _channel(tmp_path, **kw):
    home = tmp_path / "data"
    home.mkdir(exist_ok=True)
    env = mcp_host.child_env("fx", home, {"fixture": "sekret-key"})
    return ProcessChannel("fx", [sys.executable, str(FIXTURE)], env, home,
                          Owners(tmp_path / "mind"), respond=Mind().respond,
                          mind_name="Sophia", **kw)



def test_max_bytes_constant():
    assert channel_host.STDERR_LOG_MAX_BYTES == 1024 * 1024


def test_stderr_lands_in_the_log(tmp_path):
    log = tmp_path / "logs" / "channels" / "fx.log"

    async def main():
        ch = _channel(tmp_path, stderr_log=log)
        await ch.start()
        try:
            assert await wait_for(lambda: ch.connected())
            assert await wait_for(lambda: log.exists() and b"STDERR-MARKER" in log.read_bytes())
        finally:
            await ch.close()
    run(main())


def test_big_log_rotates_before_spawn(tmp_path):
    log = tmp_path / "logs" / "channels" / "fx.log"
    log.parent.mkdir(parents=True)
    log.write_bytes(b"OLD" * (channel_host.STDERR_LOG_MAX_BYTES // 3 + 10))
    (log.parent / "fx.log.1").write_bytes(b"OLDER")

    async def main():
        ch = _channel(tmp_path, stderr_log=log)
        await ch.start()
        try:
            assert await wait_for(lambda: log.exists() and b"STDERR-MARKER" in log.read_bytes())
        finally:
            await ch.close()
    run(main())
    rotated = (log.parent / "fx.log.1").read_bytes()
    assert rotated.startswith(b"OLDOLD")
    assert b"OLDER" not in rotated
    assert log.stat().st_size < 4096


def test_small_log_appends(tmp_path):
    log = tmp_path / "fx.log"
    log.write_bytes(b"EARLIER LINE\n")

    async def main():
        ch = _channel(tmp_path, stderr_log=log)
        await ch.start()
        try:
            assert await wait_for(lambda: b"STDERR-MARKER" in log.read_bytes())
        finally:
            await ch.close()
    run(main())
    data = log.read_bytes()
    assert data.startswith(b"EARLIER LINE\n")
    assert not (tmp_path / "fx.log.1").exists()


def test_crash_restart_appends_again(tmp_path):
    log = tmp_path / "fx.log"

    async def main():
        ch = _channel(tmp_path, stderr_log=log, backoff=(0.2,))
        await ch.start()
        try:
            assert await wait_for(lambda: ch.connected())
            await ch.notify("test_crash", {})
            assert await wait_for(lambda: log.exists() and log.read_bytes().count(b"STDERR-MARKER") >= 2, timeout=10)
        finally:
            await ch.close()
    run(main())


def test_unopenable_log_falls_back_and_still_starts(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a directory")
    log = blocker / "fx.log"

    async def main():
        ch = _channel(tmp_path, stderr_log=log)
        await ch.start()
        try:
            assert await wait_for(lambda: ch.connected())
        finally:
            await ch.close()
    run(main())


def test_default_is_unchanged(tmp_path):
    async def main():
        ch = _channel(tmp_path)
        await ch.start()
        try:
            assert await wait_for(lambda: ch.connected())
        finally:
            await ch.close()
    run(main())
    assert not list(tmp_path.rglob("*.log"))


def test_ext_runtime_passes_a_log_per_channel():
    src = (ROOT / "harness" / "ext_runtime.py").read_text(encoding="utf-8")
    assert "stderr_log=" in src
    assert '"logs"' in src and '"channels"' in src
