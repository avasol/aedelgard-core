"""Acceptance tests for Discord owner-DM typing lease conv resolution.

When an owner sends a Discord DM, InboundRouter unifies journal history under
key ``'tower'`` inside ``channel_models.owner_surface_scope(conv)``. ProcessChannel
must resolve the activity lease's ``conv`` to the real Discord DM conversation
id (never ``'tower'``, which raises ``ValueError: bad conversation id: 'tower'``
in the Discord worker's ``parse_conv``).
"""
from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import pytest

from harness import channel_migration as cm
from harness import channel_models
from harness import pill_sync
from harness.channel_host import ProcessChannel
from harness.channel_owners import Owners

ROOT = Path(__file__).resolve().parents[1]
DISCORD_MAIN = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"


def _load_discord_mod():
    spec = importlib.util.spec_from_file_location("discord_tower_lease_test", DISCORD_MAIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _reset_pills():
    pill_sync.reset()
    yield
    pill_sync.reset()


def test_active_surface_conv_reflects_owner_surface_scope():
    assert channel_models.active_surface_conv() is None
    with channel_models.owner_surface_scope("555111222"):
        assert channel_models.active_surface_conv() == "555111222"
        with channel_models.owner_surface_scope("777888999"):
            assert channel_models.active_surface_conv() == "777888999"
        assert channel_models.active_surface_conv() == "555111222"
    assert channel_models.active_surface_conv() is None


def test_owner_dm_inbound_sends_real_discord_conv_not_tower_and_parses_cleanly(tmp_path):
    discord_mod = _load_discord_mod()

    async def scenario():
        owners = Owners(tmp_path)
        owners.bind(cm.DISCORD_EXT, "42", conv="555111222")
        owners.set_default_place(cm.DISCORD_EXT, "555111222")

        seen_respond = []
        activity_events = []
        sent_messages = []

        async def respond(content, key):
            # Inside respond, the start activity lease must already be emitted.
            seen_respond.append((content, key, len(activity_events)))
            return "acknowledged"

        ch = ProcessChannel(cm.DISCORD_EXT, [], {}, tmp_path, owners, respond=respond)

        async def notify(method, params):
            if method == "activity":
                activity_events.append(dict(params))

        async def fake_send(conv, text, attachments=None, reply_to=None, pill_group_id=None):
            sent_messages.append((conv, text))
            return True

        ch.notify = notify
        ch._router.send = fake_send
        ch.connected = lambda: True

        await ch._router.on_message({
            "conv": "555111222",
            "sender": "42",
            "sender_name": "operator",
            "text": "status report",
        })

        assert len(seen_respond) == 1
        assert seen_respond[0][1] == "tower"
        assert seen_respond[0][2] == 1  # active=True sent before respond ran

        assert len(activity_events) == 2
        start, stop = activity_events
        assert start["conv"] == "555111222"
        assert stop["conv"] == "555111222"
        assert start["active"] is True and stop["active"] is False
        assert start["turn_id"] == stop["turn_id"]
        assert start["lease_seconds"] == 30.0

        # The emitted conv must parse cleanly in the Discord worker without ValueError.
        assert discord_mod.parse_conv(start["conv"]) == ("channel", 555111222)

    asyncio.run(scenario())


def test_second_bound_owner_dm_uses_incoming_dm_conv_from_scope(tmp_path):
    async def scenario():
        owners = Owners(tmp_path)
        owners.bind(cm.DISCORD_EXT, "42", conv="555111222")
        owners.bind(cm.DISCORD_EXT, "43", conv="777888999")
        owners.set_default_place(cm.DISCORD_EXT, "555111222")

        activity_events = []

        async def respond(content, key):
            return "ok"

        ch = ProcessChannel(cm.DISCORD_EXT, [], {}, tmp_path, owners, respond=respond)

        async def notify(method, params):
            if method == "activity":
                activity_events.append(dict(params))

        async def fake_send(conv, text, attachments=None, reply_to=None, pill_group_id=None):
            return True

        ch.notify = notify
        ch._router.send = fake_send
        ch.connected = lambda: True

        # Message arrives on the second bound DM (777888999), not the default (555111222).
        await ch._router.on_message({
            "conv": "777888999",
            "sender": "43",
            "sender_name": "operator",
            "text": "ping from second dm",
        })

        assert [e["conv"] for e in activity_events] == ["777888999", "777888999"]

        # Also works for dm:<sender> conversations.
        activity_events.clear()
        await ch._router.on_message({
            "conv": "dm:42",
            "sender": "42",
            "sender_name": "operator",
            "text": "ping via dm prefix",
        })
        assert [e["conv"] for e in activity_events] == ["dm:42", "dm:42"]

    asyncio.run(scenario())


def test_direct_tower_key_falls_back_to_owner_conv_and_guild_channel_stays_verbatim(tmp_path):
    async def scenario():
        owners = Owners(tmp_path)
        owners.bind(cm.DISCORD_EXT, "42", conv="555111222")
        owners.set_default_place(cm.DISCORD_EXT, "555111222")

        activity_events = []

        async def respond(content, key):
            return "ok"

        ch = ProcessChannel(cm.DISCORD_EXT, [], {}, tmp_path, owners, respond=respond)

        async def notify(method, params):
            if method == "activity":
                activity_events.append(dict(params))

        ch.notify = notify
        ch.connected = lambda: True

        # Direct respond("...", "tower") outside owner_surface_scope falls back to owners.conv_for.
        await ch._router.respond("direct", "tower")
        assert [e["conv"] for e in activity_events] == ["555111222", "555111222"]

        # A guild channel key (not 'tower') continues to pass straight through.
        activity_events.clear()
        await ch._router.respond("guild msg", "888777666")
        assert [e["conv"] for e in activity_events] == ["888777666", "888777666"]

    asyncio.run(scenario())
