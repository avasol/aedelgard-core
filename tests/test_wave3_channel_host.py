"""Nine Invariants Wave 3 — Channel host single-flight restart tests (D2).

Covers Link Law (one token, one holder):
  D2a: _on_eof while a _restart task is already pending/running must not spawn
       a second concurrent _restart task.
  D2b: _restart must not spawn a second process when a healthy live process is
       already running.
  D2c: _restart failure + concurrent _on_eof must schedule at most one retry
       and never double-spawn.
"""
from __future__ import annotations

import asyncio


class _FakeProc:
    def __init__(self, alive=True):
        self._alive = alive
        self.terminated = False
        self.killed = False

    def poll(self):
        return None if self._alive else 0

    def terminate(self):
        self.terminated = True
        self._alive = False

    def kill(self):
        self.killed = True
        self._alive = False


def test_d2_on_eof_does_not_schedule_duplicate_restart_task():
    """If _restart_task is already pending/running, _on_eof must not create a
    second concurrent _restart task."""
    from harness.channel_host import ProcessChannel

    async def _run():
        host = ProcessChannel(
            name="discord",
            cmd=["python3", "-c", "pass"],
            env={},
            cwd=".",
            owners=None,
            respond=None,
            backoff=(0.05, 0.1),
        )
        host._loop = asyncio.get_running_loop()
        proc = _FakeProc(alive=False)
        host._proc = proc

        spawns = []

        def _fake_spawn():
            spawns.append(1)
            host._proc = _FakeProc(alive=True)

        async def _fake_request(method, params):
            return {"account": "bot"}

        host._spawn = _fake_spawn
        host.request = _fake_request

        # Trigger _on_eof twice before the backoff expires (simulating race)
        host._on_eof(proc)
        first_task = host._restart_task
        host._proc = proc
        host._on_eof(proc)
        second_task = host._restart_task

        assert first_task is not None
        assert second_task is first_task, "second _on_eof created a duplicate _restart task"

        await asyncio.wait_for(first_task, timeout=1.0)
        assert len(spawns) == 1, f"expected 1 spawn, got {len(spawns)}"

    asyncio.run(_run())


def test_d2_restart_skips_spawn_when_healthy_proc_already_alive():
    """If a healthy live process is already running when _restart wakes from
    backoff, it must not spawn a second process on the same token."""
    from harness.channel_host import ProcessChannel

    async def _run():
        host = ProcessChannel(
            name="discord",
            cmd=["python3", "-c", "pass"],
            env={},
            cwd=".",
            owners=None,
            respond=None,
            backoff=(0.01,),
        )
        host._loop = asyncio.get_running_loop()
        host._proc = _FakeProc(alive=True)
        host._hello_ok = True

        spawns = []
        host._spawn = lambda: spawns.append(1)

        await host._restart(0.0)
        assert len(spawns) == 0, "restarted even though a healthy live process already existed"

    asyncio.run(_run())


def test_d2_failed_hello_with_concurrent_eof_never_double_spawns():
    """When _spawn succeeds, _on_eof fires during hello, and hello raises:
    at most one retry task may be scheduled and no two processes may coexist."""
    from harness.channel_host import ProcessChannel

    async def _run():
        host = ProcessChannel(
            name="discord",
            cmd=["python3", "-c", "pass"],
            env={},
            cwd=".",
            owners=None,
            respond=None,
            backoff=(0.02, 0.05),
        )
        host._loop = asyncio.get_running_loop()
        spawned_procs = []
        attempts = {"n": 0}

        def _fake_spawn():
            p = _FakeProc(alive=True)
            spawned_procs.append(p)
            host._proc = p

        async def _fake_request(method, params):
            attempts["n"] += 1
            if attempts["n"] == 1:
                # Simulate stdout EOF arriving mid-hello AND hello raising
                cur = host._proc
                host._on_eof(cur)
                raise RuntimeError("hello failed on first attempt")
            return {"account": "bot"}

        host._spawn = _fake_spawn
        host.request = _fake_request

        t = asyncio.create_task(host._restart(0.0))
        host._restart_task = t
        await asyncio.wait_for(t, timeout=1.0)

        # Wait for the single retry task to complete
        if host._restart_task and host._restart_task is not t:
            await asyncio.wait_for(host._restart_task, timeout=1.0)

        alive = [p for p in spawned_procs if p.poll() is None]
        assert len(alive) == 1, f"expected exactly 1 live process, found {len(alive)} of {len(spawned_procs)}"
        assert len(spawned_procs) == 2, f"expected 1 failed + 1 retry spawn, got {len(spawned_procs)}"

    asyncio.run(_run())
