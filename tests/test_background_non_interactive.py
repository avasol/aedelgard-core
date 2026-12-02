"""Background turns (Steward, Dreamer) are strictly non-interactive.

Silent background rhythms must never page the operator with interactive red or
DEFCON approval cards on Discord, Tower, Edge, or console callbacks. Any
approval request originating from a background channel (`steward`, `reflection`)
must fail closed immediately with ``"background_refused"`` without calling
``ui_approval.ask_everywhere``, ``ChannelHub.can_ask``, or
``approval_callback``.
"""
from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest


def test_is_background_channel_identifies_silent_rhythms():
    from harness.background_turns import is_background_channel

    assert is_background_channel("steward") is True
    assert is_background_channel("reflection") is True

    for fg in ("tower", "default", "heartbeat", "morning", "goodnight",
               "wake", "drone", "dead_drop", "job", "123456789012345678", "", None):
        assert is_background_channel(fg) is False, f"{fg!r} should not be background"


@pytest.mark.parametrize("bg_source", ["steward", "reflection"])
@pytest.mark.parametrize("tier", ["red", "defcon"])
def test_ask_human_refuses_background_turns_without_paging_surfaces(monkeypatch, bg_source, tier):
    from harness import agent as agent_mod
    from harness import ui_approval
    from harness.channels import ChannelHub

    ask_everywhere_called = []

    async def _boom_ask_everywhere(*args, **kwargs):
        ask_everywhere_called.append((args, kwargs))
        return "allowed"

    monkeypatch.setattr(ui_approval, "ask_everywhere", _boom_ask_everywhere)

    hub = MagicMock(spec=ChannelHub)
    hub.can_ask.side_effect = AssertionError("hub.can_ask() must not be called for background turns")

    callback_called = []

    async def _boom_callback(text, t):
        callback_called.append((text, t))
        return True

    dummy_agent = MagicMock()
    dummy_agent.channels = hub
    dummy_agent.approval_callback = _boom_callback

    async def _progress(**ev):
        raise AssertionError("progress surface must not be emitted to for background approval refusal")

    outcome = asyncio.run(
        agent_mod.ask_human(
            dummy_agent,
            "python3 -c 'import os; os.stat(\"local-keyring.enc\")'",
            tier,
            _progress,
            reason="touches secret file",
            source=bg_source,
        )
    )
    assert outcome == "background_refused"
    assert ask_everywhere_called == []
    assert callback_called == []


@pytest.mark.parametrize("fg_source", ["heartbeat", "morning", "goodnight", "wake", "tower", "default"])
def test_ask_human_still_pages_for_foreground_channels(monkeypatch, fg_source):
    from harness import agent as agent_mod
    from harness import ui_approval

    seen = []

    async def _fake_ask_everywhere(command, tier, emit=None, hub=None, card=None):
        seen.append((command, tier, card))
        return "allowed"

    monkeypatch.setattr(ui_approval, "ask_everywhere", _fake_ask_everywhere)

    async def _progress(**ev):
        pass

    dummy_agent = MagicMock()
    dummy_agent.channels = None

    outcome = asyncio.run(
        agent_mod.ask_human(
            dummy_agent,
            "git push origin main",
            "red",
            _progress,
            reason="remote push",
            source=fg_source,
        )
    )
    assert outcome == "allowed"
    assert len(seen) == 1


def test_background_refusal_message_helper_is_clear_and_actionable():
    from harness.background_turns import background_refusal_message

    msg = background_refusal_message("steward", "defcon", "stat local-keyring.enc")
    low = msg.lower()
    assert "[blocked]" in low
    assert "non-interactive" in low
    assert "steward" in low
    assert "defcon" in low
    assert "palace" in low or "skip" in low


def test_agent_shell_approval_handles_background_refused_without_denial_breaker():
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent / "harness" / "agent.py").read_text(encoding="utf-8")
    assert "background_refused" in src, (
        "harness/agent.py must explicitly handle the 'background_refused' outcome from ask_human"
    )
