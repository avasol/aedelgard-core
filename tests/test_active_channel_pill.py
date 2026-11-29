"""ACTIVE CHANNEL PILL — /api/activity names which foreground channel holds the brain.

When a turn is running on Discord, Tower, Edge, or a scheduled channel (morning,
goodnight, heartbeat, wake, drone, dead_drop), the operator looking at Tower
should know WHICH channel is holding the brain — not just a bare 'Mind working'.
Background rhythms (Steward, Dreamer) stay out of active_channels, and raw
numeric Discord snowflake IDs are never leaked verbatim.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from harness import background_turns


def _agent(turns, channels):
    return SimpleNamespace(_running_turns=set(turns), _running_channels=dict(channels))


def test_active_channels_maps_known_foreground_channels():
    ag = _agent(
        {"t1", "t2", "t3"},
        {"t1": "tower", "t2": "edge", "t3": "morning"},
    )
    assert background_turns.active_channels(ag) == ["Edge", "Morning", "Tower"]


def test_active_channels_maps_discord_snowflake_without_leaking_id():
    snowflake = "1000000000000000001"
    ag = _agent({"t1"}, {"t1": snowflake})
    ch = background_turns.active_channels(ag)
    assert ch == ["Discord"]
    assert snowflake not in " ".join(ch)


def test_active_channels_maps_discord_prefixes_and_dead_drop():
    ag = _agent(
        {"t1", "t2", "t3", "t4"},
        {"t1": "discord:dm", "t2": "dead_drop", "t3": "wake", "t4": "heartbeat"},
    )
    assert background_turns.active_channels(ag) == ["Dead drop", "Discord", "Heartbeat", "Wake"]


def test_active_channels_excludes_background_rhythms():
    ag = _agent(
        {"t1", "t2", "t3"},
        {"t1": "steward", "t2": "reflection", "t3": "tower"},
    )
    assert background_turns.active_channels(ag) == ["Tower"]


def test_active_channels_only_background_is_empty():
    ag = _agent({"t1", "t2"}, {"t1": "steward", "t2": "reflection"})
    assert background_turns.active_channels(ag) == []


def test_active_channels_deduplicates_and_fails_closed():
    ag = _agent({"t1", "t2"}, {"t1": "1000000000000000001", "t2": "discord"})
    assert background_turns.active_channels(ag) == ["Discord"]
    assert background_turns.active_channels(None) == []
    assert background_turns.active_channels(_agent({"t1"}, {})) == []


def test_api_activity_exposes_active_channels():
    from tower.app import create_tower

    snowflake = "1000000000000000002"
    ag = _agent({"t1", "t2"}, {"t1": snowflake, "t2": "steward"})
    app = create_tower(agent=ag, scheduler=None)
    client = app.test_client()

    resp = client.get("/api/activity")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["brain_busy"] is True
    assert data["active_channels"] == ["Discord"]
    assert snowflake not in resp.get_data(as_text=True)


def test_api_activity_active_channels_empty_when_idle():
    from tower.app import create_tower

    ag = _agent(set(), {})
    app = create_tower(agent=ag, scheduler=None)
    client = app.test_client()

    resp = client.get("/api/activity")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["brain_busy"] is False
    assert data["active_channels"] == []
