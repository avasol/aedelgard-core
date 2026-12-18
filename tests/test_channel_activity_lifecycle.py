"""Acceptance tests for I-020 (SPEC_channels.md §4.2): channel activity lease lifecycle."""
from __future__ import annotations

import asyncio
import importlib.util
import math
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import channels as _channels
from harness.channel_host import ProcessChannel
from harness.channels import ChannelHub
from harness.scheduler import Scheduler

ROOT = Path(__file__).resolve().parents[1]
DISCORD_MAIN = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"


def _load_discord_mod():
    spec = importlib.util.spec_from_file_location("discord_activity_lease_test", DISCORD_MAIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_discord_worker():
    mod = _load_discord_mod()
    w = object.__new__(mod.DiscordWorker)
    w._activity_leases = {}
    w._typing_tasks = {}
    w._activity_watchers = {}
    w.loop = None
    w.client = None
    calls = []

    class _DummyFut:
        def __init__(self):
            self._done = False

        def done(self):
            return self._done

        def cancel(self):
            self._done = True

    def start_typing(conv):
        calls.append(("start", conv))
        w._typing_tasks[conv] = _DummyFut()

    def stop_typing(conv):
        calls.append(("stop", conv))
        fut = w._typing_tasks.pop(conv, None)
        if fut is not None:
            fut.cancel()

    w._start_typing = start_typing
    w._stop_typing = stop_typing
    return mod, w, calls


# 1. Hub pins one target at entry and releases on cancellation and error.
@pytest.mark.parametrize("exc_cls", [None, ValueError, asyncio.CancelledError])
def test_hub_activity_pins_target_and_releases_on_exit(exc_cls):
    async def scenario():
        events = []

        class Channel:
            name = "test"

            def connected(self):
                return True

            @asynccontextmanager
            async def activity(self):
                events.append("start")
                try:
                    yield
                finally:
                    events.append("stop")

        hub = ChannelHub()
        hub.register(Channel())
        if exc_cls is None:
            async with hub.activity():
                hub.unregister("test")
        else:
            with pytest.raises(exc_cls):
                async with hub.activity():
                    hub.unregister("test")
                    raise exc_cls("boom")
        assert events == ["start", "stop"]

    asyncio.run(scenario())


# 2. Legacy channel with no activity() and hub with none are no-ops.
def test_legacy_channel_and_hub_without_activity_are_noops():
    async def scenario():
        hub = ChannelHub()
        hub.register(SimpleNamespace(name="legacy", connected=lambda: True))
        async with hub.activity():
            pass
        async with _channels.hub_activity(SimpleNamespace()):
            pass
        async with _channels.hub_activity(None):
            pass

    asyncio.run(scenario())


# 3. ProcessChannel.activity() sends active: True then active: False with the same turn_id.
def test_process_channel_activity_sends_start_and_stop_with_same_turn_id(tmp_path):
    async def scenario():
        owners = SimpleNamespace(conv_for=lambda name: "owner-conv")
        seen_respond = []

        async def respond(content, key):
            seen_respond.append((content, key, len(events)))
            return "ok"

        ch = ProcessChannel("test", [], {}, tmp_path, owners, respond=respond)
        events = []

        async def notify(method, params):
            events.append((method, dict(params)))

        ch.notify = notify
        ch.connected = lambda: True

        with pytest.raises(ValueError):
            async with ch.activity():
                raise ValueError("turn failed")

        assert len(events) == 2
        assert all(m == "activity" for m, _ in events)
        start, stop = events[0][1], events[1][1]
        assert start["conv"] == stop["conv"] == "owner-conv"
        assert start["active"] is True and stop["active"] is False
        assert start["turn_id"] and start["turn_id"] == stop["turn_id"]
        assert start["lease_seconds"] == 30.0

        # Inbound _wrap_respond also wraps authenticated turns in an activity lease.
        events.clear()
        reply = await ch._router.respond("hello", "test:c42")
        assert reply == "ok"
        assert seen_respond == [("hello", "test:c42", 1)]
        assert len(events) == 2
        assert events[0][1]["conv"] == "c42" and events[0][1]["active"] is True
        assert events[1][1]["conv"] == "c42" and events[1][1]["active"] is False
        assert events[0][1]["turn_id"] == events[1][1]["turn_id"]

    asyncio.run(scenario())


# 4. Overlapping leases on one conversation + intermediate delivery + dead-indicator renewal.
def test_overlapping_leases_and_intermediate_delivery_on_discord_worker():
    _, w, calls = _make_discord_worker()
    w.activity({"conv": "c", "active": True, "turn_id": "a", "lease_seconds": 30})
    w.activity({"conv": "c", "active": True, "turn_id": "b", "lease_seconds": 30})
    assert calls == [("start", "c")]

    # Intermediate delivery must NOT stop the dots while a lease is live.
    w._maybe_stop_typing("c")
    assert ("stop", "c") not in calls

    # Releasing one lease leaves the other owning the dots.
    w.activity({"conv": "c", "active": False, "turn_id": "a"})
    assert ("stop", "c") not in calls

    # If the typing task died while the lease is renewed, renewal restarts it.
    w._typing_tasks.clear()
    calls.clear()
    w.activity({"conv": "c", "active": True, "turn_id": "b", "lease_seconds": 30})
    assert calls == [("start", "c")]

    # Releasing the last lease stops the dots.
    w.activity({"conv": "c", "active": False, "turn_id": "b"})
    assert calls[-1] == ("stop", "c")
    assert "c" not in w._activity_leases


# 5. Expired lease stops the dots with no delivery and no release (crash coverage).
def test_expired_lease_stops_dots_without_delivery():
    mod, w, calls = _make_discord_worker()
    w._activity_leases = {"c": {"a": mod.time.monotonic() - 1.0}}
    asyncio.run(w._activity_watch("c"))
    assert calls == [("stop", "c")]
    assert "c" not in w._activity_leases


# 6. Non-finite, huge, zero, negative, or malformed lease_seconds clamp to [1.0, 120.0].
@pytest.mark.parametrize("raw_seconds", [float("inf"), float("nan"), 1e100, 0, -5, "malformed"])
def test_lease_seconds_clamped_to_finite_bounds(raw_seconds):
    mod, w, _ = _make_discord_worker()
    before = mod.time.monotonic()
    w.activity({"conv": "c", "active": True, "turn_id": "a", "lease_seconds": raw_seconds})
    after = mod.time.monotonic()
    expiry = w._activity_leases["c"]["a"]
    assert math.isfinite(expiry)
    assert 1.0 <= expiry - before and expiry - after <= 120.0


# 7 & 8. Scheduler visible turn enters hub.activity() (and survives channel raising);
# a silent practice turn (practices.send_agent_silent) never enters hub.activity().
def test_scheduler_visible_vs_silent_turn_activity_and_fault_isolation():
    async def scenario():
        state = {"busy": False, "entered": 0, "delivered": 0}

        @asynccontextmanager
        async def track_activity():
            state["busy"] = True
            state["entered"] += 1
            try:
                yield
            finally:
                state["busy"] = False

        async def respond(prompt, channel_id=None, progress=None, origin=None):
            if channel_id == "visible":
                assert state["busy"] is True
            else:
                assert state["busy"] is False
            return "spoken reply"

        async def deliver(response, channel_id=None):
            assert state["busy"] is True
            state["delivered"] += 1

        fake = SimpleNamespace(
            agent=SimpleNamespace(respond=respond),
            hub=SimpleNamespace(activity=track_activity),
            _deliver=deliver,
            _last_send_error_kind=None,
        )
        ok = await Scheduler._send_agent_message(fake, "hello", "visible")
        assert ok is True
        assert state == {"busy": False, "entered": 1, "delivered": 1}

        # Silent turn must NOT enter hub.activity().
        from harness import practices
        out = await practices.send_agent_silent(fake, "reflect", "practice:demo")
        assert out == "spoken reply"
        assert state["entered"] == 1

        # A channel whose activity() raises on enter/exit must not fail the visible turn.
        class RaisingChannel:
            name = "broken"

            def connected(self):
                return True

            @asynccontextmanager
            async def activity(self):
                raise RuntimeError("boom on enter")
                yield

        hub = ChannelHub()
        hub.register(RaisingChannel())
        delivered_broken = []

        async def respond_ok(prompt, channel_id=None, progress=None, origin=None):
            return "still delivered"

        async def deliver_ok(response, channel_id=None):
            delivered_broken.append(response)

        fake_broken = SimpleNamespace(
            agent=SimpleNamespace(respond=respond_ok),
            hub=hub,
            _deliver=deliver_ok,
            _last_send_error_kind=None,
        )
        assert await Scheduler._send_agent_message(fake_broken, "hi", "morning") is True
        assert delivered_broken == ["still delivered"]

    asyncio.run(scenario())
