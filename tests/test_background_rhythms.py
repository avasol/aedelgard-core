"""The Steward and the Dreamer are background work, not the conversation.

Contract (harness/background_turns.py, read by GET /api/activity):
  - a running turn on the `steward` or `reflection` channel is reported in
    `background` as {channel, name, turn_id}, and does NOT set `brain_busy`;
  - every other running turn (the Tower chat, morning, goodnight, heartbeat,
    wake, drone reviews, a turn with no known channel) is the conversation and
    sets `brain_busy`, exactly as before;
  - both can be true at once;
  - the model-switch refusal names the rhythm when only a rhythm is running.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tower.app import create_tower  # noqa: E402


def _agent(running: dict | None = None, channels: bool = True):
    """A MagicMock agent with the two live maps Agent.respond maintains."""
    a = MagicMock()
    running = running or {}
    a._running_turns = set(running)
    if channels:
        a._running_channels = dict(running)
    root = Path(tempfile.mkdtemp(prefix="ae-background-"))
    (root / "config").mkdir()
    (root / "memory").mkdir()
    a.memory.config_dir = str(root / "config")
    a.memory.memory_dir = str(root / "memory")
    return a


def _activity(agent):
    return create_tower(agent=agent, scheduler=None).test_client().get("/api/activity").get_json()


def test_a_steward_turn_is_background_and_leaves_the_conversation_idle():
    d = _activity(_agent({"t1": "steward"}))
    assert d["brain_busy"] is False
    assert d["background"] == [{"channel": "steward", "name": "Steward", "turn_id": "t1"}]


def test_a_dreamer_turn_is_background_under_its_public_name():
    d = _activity(_agent({"t9": "reflection"}))
    assert d["brain_busy"] is False
    assert d["background"] == [{"channel": "reflection", "name": "Dreamer", "turn_id": "t9"}]


def test_a_conversation_and_a_rhythm_are_both_reported():
    d = _activity(_agent({"t1": "tower", "t2": "reflection"}))
    assert d["brain_busy"] is True
    assert [b["name"] for b in d["background"]] == ["Dreamer"]


@pytest.mark.parametrize("channel", ["tower", "morning", "goodnight", "heartbeat", "wake", "drone", "dead_drop"])
def test_turns_that_speak_to_the_person_stay_the_conversation(channel):
    d = _activity(_agent({"t1": channel}))
    assert d["brain_busy"] is True
    assert d["background"] == []


def test_a_turn_with_no_known_channel_counts_as_the_conversation():
    d = _activity(_agent({"t1": "steward"}, channels=False))      # an older agent: no channel map
    assert d["brain_busy"] is True
    assert d["background"] == []


def test_nothing_running_and_no_agent_are_honest_zeros():
    assert _activity(_agent())["background"] == []
    d = _activity(None)
    assert d["brain_busy"] is False and d["background"] == []


def test_the_model_switch_refusal_names_the_rhythm():
    from harness import background_turns
    assert "Steward" in background_turns.busy_reason(_agent({"t1": "steward"}))
    assert "Dreamer" in background_turns.busy_reason(_agent({"t1": "reflection"}))
    talking = background_turns.busy_reason(_agent({"t1": "tower", "t2": "steward"}))
    assert "response is running" in talking and "Steward" not in talking
    src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    assert "background_turns.busy_reason(agent)" in src, "the model switch does not say what is running"
