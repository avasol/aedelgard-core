"""The honest dots (2026-10-13).

The Discord door starts a typing indicator when a user message arrives and
stops it when the reply is delivered (``_deliver`` → ``_stop_typing``).  But
``_typing`` also carried a hard 120-second ceiling (``TYPING_SECONDS``), so on
any turn longer than two minutes the dots went dark while the mind was still
working — the user read it as "she's gone".

The contract these tests pin down:

1. The dots persist indefinitely while the turn runs — far past the old
   120-second cap.  The ONLY ordinary way they stop is cancellation
   (``_stop_typing``, fired by ``_deliver`` when the reply lands).
2. A dead-man ceiling (``TYPING_MAX_SECONDS``, >= 1 hour) still exists so a
   turn that dies without ever delivering a reply cannot leave eternal dots.
3. ``_deliver`` stops the typing task before sending (regression guard).
"""
from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"


def _load():
    spec = importlib.util.spec_from_file_location("aedelgard_discord_typing", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def m():
    return _load()


class _TypingCtx:
    def __init__(self, channel):
        self.channel = channel

    async def __aenter__(self):
        self.channel.entries += 1

    async def __aexit__(self, *exc):
        return False


class FakeChannel:
    def __init__(self):
        self.entries = 0

    def typing(self):
        return _TypingCtx(self)


class FakeWorkerSelf:
    """Just enough of DiscordWorker for the unbound ``_typing`` coroutine."""

    def __init__(self, channel):
        self._channel = channel

    async def _resolve_channel(self, conv):
        return self._channel


class FakeClock:
    """A monotonic clock advanced manually by the patched sleep."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now


def _patch_time(m, monkeypatch, clock, step):
    monkeypatch.setattr(m.time, "monotonic", clock.monotonic)

    real_sleep = asyncio.sleep

    async def fast_sleep(seconds):
        clock.now += step
        await real_sleep(0)

    monkeypatch.setattr(m.asyncio, "sleep", fast_sleep)


def test_typing_outlives_the_old_120s_cap_until_cancelled(m, monkeypatch):
    """Dots keep going well past 120s of (fake) elapsed time; cancellation —
    not a timer — is what ends them."""
    clock = FakeClock()
    _patch_time(m, monkeypatch, clock, step=60.0)  # each sleep = 1 fake minute
    channel = FakeChannel()
    fake = FakeWorkerSelf(channel)

    async def scenario():
        task = asyncio.ensure_future(m.DiscordWorker._typing(fake, "c1"))
        # Let it iterate until 10 fake minutes have passed (old cap: 2 min).
        for _ in range(200):
            await asyncio.sleep(0)
            if channel.entries >= 10:
                break
        assert channel.entries >= 10, (
            f"typing stopped after {channel.entries} beats "
            f"(~{clock.now - 1000:.0f}s fake) — the old 120s cap is back"
        )
        assert not task.done(), "typing loop exited on its own while turn ran"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())


def test_typing_dead_man_ceiling_guards_a_crashed_turn(m, monkeypatch):
    """A turn that never delivers a reply must not leave eternal dots: the
    loop returns by itself once TYPING_MAX_SECONDS have passed."""
    ceiling = getattr(m, "TYPING_MAX_SECONDS", None)
    assert ceiling is not None, "TYPING_MAX_SECONDS missing"
    assert ceiling >= 3600, "dead-man ceiling must allow at least an hour-long turn"

    clock = FakeClock()
    real_sleep = asyncio.sleep  # before the patch; the fake clock must not
    _patch_time(m, monkeypatch, clock, step=float(ceiling) / 4)
    channel = FakeChannel()
    fake = FakeWorkerSelf(channel)

    async def scenario():
        # Must complete on its own (no cancel) in a handful of iterations.
        # NOTE: wait_for is unusable here — the patched time.monotonic also
        # drives the event loop's timer clock. Bare yields only.
        task = asyncio.ensure_future(m.DiscordWorker._typing(fake, "c1"))
        for _ in range(400):
            await real_sleep(0)
            if task.done():
                break
        assert task.done(), "loop kept typing past the dead-man ceiling"
        task.result()  # returned cleanly — no exception, no cancellation

    asyncio.run(scenario())
    assert channel.entries <= 8, "loop kept typing past the dead-man ceiling"


def test_deliver_stops_typing_before_sending(m):
    """Regression guard: the reply path cancels the dots."""
    stopped = []

    class Self:
        pending = m.PendingInteractions()

        def _stop_typing(self, conv):
            stopped.append(conv)

        async def _resolve_channel(self, conv):
            return _SendChannel()

    class _SendChannel:
        async def send(self, content=None, **kw):
            pass

    asyncio.run(m.DiscordWorker._deliver(Self(), "c9", "hello"))
    assert stopped == ["c9"]
