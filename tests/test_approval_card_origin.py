"""Approval card origin/source label — end-to-end contract tests.

When a background routine (steward, heartbeat, morning, goodnight, reflection,
wake, drone, dead_drop) triggers a red-tier or DEFCON 1 approval card, every
approval surface (Discord, Tower chat, Edge widget) must show WHICH turn or
routine triggered it so the operator is never ambushed by a contextless card.
"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

_REPO = Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. format_origin mapping
# ---------------------------------------------------------------------------

def test_format_origin_maps_known_routines_and_channels():
    from harness import ui_approval

    assert ui_approval.format_origin("steward") == "steward (scheduled housekeeping)"
    assert ui_approval.format_origin("heartbeat") == "heartbeat (scheduled check)"
    assert ui_approval.format_origin("morning") == "morning (scheduled briefing)"
    assert ui_approval.format_origin("goodnight") == "goodnight (scheduled wrap-up)"
    assert ui_approval.format_origin("reflection") == "reflection (scheduled)"
    assert ui_approval.format_origin("wake") == "wake (one-shot wake)"
    assert ui_approval.format_origin("drone") == "drone (worker review)"
    assert ui_approval.format_origin("dead_drop") == "dead drop (kin letter)"
    assert ui_approval.format_origin("tower") == "tower (chat)"
    assert ui_approval.format_origin("default") == "chat"
    assert ui_approval.format_origin("123456789012345678") == "discord (chat)"
    assert ui_approval.format_origin("ext:voice") == "extension:voice"
    assert ui_approval.format_origin("") == ""
    assert ui_approval.format_origin("   ") == ""
    assert ui_approval.format_origin(None) == ""
    # Idempotent on an already-formatted label
    assert (
        ui_approval.format_origin("steward (scheduled housekeeping)")
        == "steward (scheduled housekeeping)"
    )


# ---------------------------------------------------------------------------
# 2. ui_approval.ask_everywhere propagation + backwards compatibility
# ---------------------------------------------------------------------------

def test_ask_everywhere_propagates_source_to_event_pending_and_channels():
    from harness import ui_approval

    async def _run():
        events: list[dict] = []
        pending_snapshot: list[dict] = []
        received_sources: list[str | None] = []

        async def _emit(**ev):
            events.append(ev)
            if ev.get("type") == "approval_request":
                pending_snapshot.extend(ui_approval.pending())

        class SourceAwareChannel:
            name = "source-aware"

            def connected(self):
                return True

            async def ask_approval_outcome(self, command, tier, *, source=None):
                received_sources.append(source)
                await asyncio.sleep(0.01)
                return "allowed"

        class LegacyChannel:
            name = "legacy-chan"

            def connected(self):
                return True

            async def ask_approval_outcome(self, command, tier):
                # Deliberately does NOT accept source kwarg — must not raise TypeError
                await asyncio.sleep(0.2)
                return "denied"

        class FakeHub:
            def asking_channels(self):
                return [SourceAwareChannel(), LegacyChannel()]

        outcome = await ui_approval.ask_everywhere(
            "rm -rf /tmp/demo",
            "red",
            emit=_emit,
            hub=FakeHub(),
            card={"source": "steward (scheduled housekeeping)"},
        )
        assert outcome == "allowed"
        req_events = [e for e in events if e.get("type") == "approval_request"]
        assert len(req_events) == 1
        assert req_events[0].get("source") == "steward (scheduled housekeeping)"
        assert len(pending_snapshot) == 1
        assert pending_snapshot[0].get("source") == "steward (scheduled housekeeping)"
        assert received_sources == ["steward (scheduled housekeeping)"]

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 3. agent.ask_human propagates source -> ui_approval.ask_everywhere
# ---------------------------------------------------------------------------

def test_ask_human_passes_formatted_source_to_ask_everywhere(monkeypatch):
    from harness import agent as agent_mod
    from harness import ui_approval

    captured: dict = {}

    async def _fake_ask_everywhere(command, tier, emit=None, hub=None, card=None):
        captured["command"] = command
        captured["tier"] = tier
        captured["card"] = card
        return "allowed"

    monkeypatch.setattr(ui_approval, "ask_everywhere", _fake_ask_everywhere)

    async def _progress(**ev):
        pass

    dummy_agent = MagicMock()
    dummy_agent.channels = None

    outcome = asyncio.run(
        agent_mod.ask_human(
            dummy_agent,
            "echo hi",
            "red",
            _progress,
            reason="touches protected path",
            source="steward",
        )
    )
    assert outcome == "allowed"
    assert captured["card"] == {
        "reason": "touches protected path",
        "source": "steward (scheduled housekeeping)",
    }


def test_agent_ask_human_call_sites_pass_channel_id():
    src = _read("harness/agent.py")
    assert "source=channel_id" in src, (
        "agent.py must pass source=channel_id to ask_human so every turn stamps its origin"
    )


# ---------------------------------------------------------------------------
# 4. channel_host.ask_approval_outcome includes source in JSON-RPC notify
# ---------------------------------------------------------------------------

def test_channel_host_ask_approval_outcome_sends_source_when_provided():
    from harness.channel_host import ChannelHost

    async def _run():
        host = object.__new__(ChannelHost)
        host.name = "test-channel"
        host.owners = MagicMock()
        host.owners.conv_for.return_value = "conv-1"
        host.connected = lambda: True
        host._approvals = {}
        host.approval_timeout = 5.0
        host._settled_surface = None

        sent: list[tuple[str, dict]] = []

        async def _notify(method, params):
            sent.append((method, params))
            if method == "ask_approval":
                aid = params["id"]
                fut = host._approvals[aid]["fut"]
                if not fut.done():
                    fut.set_result(True)

        host.notify = _notify
        host._safe_notify_closed = AsyncMock()

        res1 = await host.ask_approval_outcome(
            "git status", "red", source="heartbeat (scheduled check)"
        )
        assert res1 == "allowed"
        assert sent[0][0] == "ask_approval"
        assert sent[0][1].get("source") == "heartbeat (scheduled check)"

        sent.clear()
        res2 = await host.ask_approval_outcome("git status", "red")
        assert res2 == "allowed"
        assert "source" not in sent[0][1]

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 5. Discord extension renders Origin line on both DEFCON and standard cards
# ---------------------------------------------------------------------------

def _load_discord_main():
    path = _REPO / "extensions_builtin/aedelgard-discord/server/main.py"
    spec = importlib.util.spec_from_file_location("discord_ext_main_origin_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_discord_approval_card_renders_origin_for_defcon_and_red():
    mod = _load_discord_main()

    async def _run():
        sent_messages: list[str] = []

        class FakeChannel:
            async def send(self, content, view=None):
                sent_messages.append(content)
                return MagicMock()

        worker = object.__new__(mod._DiscordWorker)
        worker._approvals = {}
        worker._resolve_channel = AsyncMock(return_value=FakeChannel())

        # DEFCON with source
        await worker._ask_approval({
            "id": "a1",
            "conv": "123",
            "tier": "defcon",
            "command": "python3 check.py",
            "source": "steward (scheduled housekeeping)",
        })
        assert "**Origin:** steward (scheduled housekeeping)" in sent_messages[-1]
        assert "DEFCON 1" in sent_messages[-1]

        # Standard red with source
        await worker._ask_approval({
            "id": "a2",
            "conv": "123",
            "tier": "red",
            "command": "rm /tmp/foo",
            "source": "heartbeat (scheduled check)",
        })
        assert "**Origin:** heartbeat (scheduled check)" in sent_messages[-1]
        assert "Approval needed (red)" in sent_messages[-1]

        # Standard red without source — must not print dangling Origin label
        await worker._ask_approval({
            "id": "a3",
            "conv": "123",
            "tier": "red",
            "command": "rm /tmp/bar",
        })
        assert "Origin:" not in sent_messages[-1]

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 6. Edge approval_view + Tower chat.html + Edge widget index.html
# ---------------------------------------------------------------------------

def test_edge_approval_view_propagates_source(monkeypatch):
    from harness import edge as edge_mod
    from harness import ui_approval

    monkeypatch.setattr(
        ui_approval,
        "pending",
        lambda: [
            {
                "approval_id": "id-1",
                "command": "rm /tmp/a",
                "source": "steward (scheduled housekeeping)",
            },
            {
                "approval_id": "id-2",
                "command": "rm /tmp/b",
            },
        ],
    )
    monkeypatch.setattr(ui_approval, "closed", lambda: {})

    pending, _ = edge_mod.approval_view()
    assert pending[0].get("source") == "steward (scheduled housekeeping)"
    assert "source" not in pending[1]


def test_tower_and_edge_templates_render_approval_origin():
    chat_html = _read("tower/templates/chat.html")
    assert "ev.source" in chat_html and "ac-origin" in chat_html, (
        "Tower chat.html approval card must render ev.source in an .ac-origin element"
    )
    edge_html = _read("tower/edge_widget/index.html")
    assert "row.source" in edge_html and "approval-origin" in edge_html, (
        "Edge widget index.html approval card must render row.source in an .approval-origin element"
    )
