"""A1 — ONE ASKING (docs/SPEC_convoy5.md): one approval gate, every surface."""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import ui_approval  # noqa: E402
from harness.channels import ChannelHub  # noqa: E402


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _clean_registry():
    ui_approval._pending.clear()
    ui_approval._closed.clear()
    yield
    ui_approval._pending.clear()
    ui_approval._closed.clear()


class OutcomeChannel:
    """A chat channel speaking the A1.4 outcome protocol."""

    def __init__(self, name="fx", outcome="allowed", delay=0.05, connected=True):
        self.name = name
        self.outcome = outcome
        self.delay = delay
        self._connected = connected
        self.asked = []
        self.cancelled = False

    def connected(self):
        return self._connected

    async def deliver(self, text):
        return True

    async def ask_approval(self, command, tier):
        return (await self.ask_approval_outcome(command, tier)) == "allowed"

    async def ask_approval_outcome(self, command, tier):
        self.asked.append((command, tier))
        try:
            await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class BoolChannel:
    def __init__(self, name="legacy", answer=True, delay=0.05):
        self.name = name
        self.answer = answer
        self.delay = delay
        self.asked = []

    def connected(self):
        return True

    async def deliver(self, text):
        return True

    async def ask_approval(self, command, tier):
        self.asked.append((command, tier))
        await asyncio.sleep(self.delay)
        return self.answer


class PendingReader(OutcomeChannel):
    reads_pending = True


def _hub(*channels):
    hub = ChannelHub()
    for c in channels:
        hub.register(c)
    return hub


def _short_timeout(monkeypatch, minutes="0.01"):
    monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", minutes)


# ── A1.3 the hub names who to ask ─────────────────────────────────

def test_asking_channels_skip_pending_readers_and_disconnected():
    a = OutcomeChannel("discord")
    off = OutcomeChannel("off", connected=False)
    edge = PendingReader("edge")
    hub = _hub(a, off, edge)
    assert [c.name for c in hub.asking_channels()] == ["discord"]


def test_edge_channel_reads_pending():
    from tower.edge import EdgeChannel
    assert getattr(EdgeChannel, "reads_pending", False) is True


# ── A1.1/A1.2 one gate, every surface ─────────────────────────────

def test_gate_is_pending_for_tower_and_asked_on_the_channel():
    ch = OutcomeChannel("discord", outcome="allowed", delay=0.3)
    seen = {}

    async def main():
        task = asyncio.ensure_future(ui_approval.ask_everywhere("rm x", "red", None, _hub(ch)))
        await asyncio.sleep(0.1)
        seen["pending"] = [p["command"] for p in ui_approval.pending()]
        return await task

    assert run(main()) == "allowed"
    assert seen["pending"] == ["rm x"]
    assert ch.asked == [("rm x", "red")]
    assert ui_approval.closed()[-1]["outcome"] == "approved"
    assert ui_approval.pending() == []


def test_tower_answer_wins_and_cancels_the_channel_card():
    ch = OutcomeChannel("discord", outcome="allowed", delay=30)

    async def main():
        task = asyncio.ensure_future(ui_approval.ask_everywhere("rm y", "red", None, _hub(ch)))
        await asyncio.sleep(0.1)
        aid = ui_approval.pending()[0]["approval_id"]
        assert ui_approval.resolve(aid, False, surface="tower") is True
        out = await asyncio.wait_for(task, 5)
        await asyncio.sleep(0.05)
        return out

    assert run(main()) == "denied"
    assert ch.cancelled is True


def test_cannot_ask_does_not_deny_for_everyone():
    mute = OutcomeChannel("mute", outcome="cannot_ask", delay=0)
    real = OutcomeChannel("discord", outcome="allowed", delay=0.2)
    assert run(ui_approval.ask_everywhere("rm z", "red", None, _hub(mute, real))) == "allowed"


def test_a_channel_timeout_or_error_drops_out(monkeypatch):
    _short_timeout(monkeypatch)  # 0.6 s gate deadline
    slow = OutcomeChannel("a", outcome="timed_out", delay=0)
    broken = OutcomeChannel("b", outcome=RuntimeError("socket gone"), delay=0)
    assert run(ui_approval.ask_everywhere("rm t", "red", None, _hub(slow, broken))) == "timed_out"


def test_bool_channel_false_is_a_denial():
    ch = BoolChannel(answer=False, delay=0.01)
    assert run(ui_approval.ask_everywhere("rm b", "red", None, _hub(ch))) == "denied"


def test_pending_reader_is_not_asked_separately():
    edge = PendingReader("edge", outcome="allowed", delay=0)
    real = OutcomeChannel("discord", outcome="denied", delay=0.1)
    assert run(ui_approval.ask_everywhere("rm e", "red", None, _hub(edge, real))) == "denied"
    assert edge.asked == []


def test_no_hub_no_emit_still_waits_in_pending(monkeypatch):
    _short_timeout(monkeypatch)
    seen = {}

    async def main():
        task = asyncio.ensure_future(ui_approval.ask_everywhere("rm n", "red"))
        await asyncio.sleep(0.1)
        seen["n"] = len(ui_approval.pending())
        return await task

    assert run(main()) == "timed_out"
    assert seen["n"] == 1


def test_emit_receives_the_card_events():
    events = []

    async def emit(**ev):
        events.append(ev["type"])

    async def main():
        task = asyncio.ensure_future(ui_approval.ask_everywhere("rm s", "red", emit, None))
        await asyncio.sleep(0.05)
        ui_approval.resolve(ui_approval.pending()[0]["approval_id"], True)
        return await task

    assert run(main()) == "allowed"
    assert events[0] == "approval_request" and events[-1] == "approval_resolved"


# ── A1.6 the record ───────────────────────────────────────────────

def test_one_log_line_names_outcome_and_surface(caplog):
    ch = OutcomeChannel("discord", outcome="allowed", delay=0.02)
    with caplog.at_level(logging.INFO):
        run(ui_approval.ask_everywhere("rm logged", "red", None, _hub(ch)))
    lines = [r.getMessage() for r in caplog.records if "Approval" in r.getMessage()
             and "via" in r.getMessage()]
    assert len(lines) == 1
    assert "allowed via discord" in lines[0] and "rm logged" in lines[0]


def test_tower_and_edge_surfaces_are_named(caplog):
    async def main(surface):
        task = asyncio.ensure_future(ui_approval.ask_everywhere(f"rm {surface}", "red"))
        await asyncio.sleep(0.05)
        ui_approval.resolve(ui_approval.pending()[0]["approval_id"], True, surface=surface)
        return await task

    with caplog.at_level(logging.INFO):
        run(main("tower"))
        run(main("edge"))
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "allowed via tower: rm tower" in text
    assert "allowed via edge: rm edge" in text


def test_timeout_surface_is_named(monkeypatch, caplog):
    _short_timeout(monkeypatch)
    with caplog.at_level(logging.INFO):
        run(ui_approval.ask_everywhere("rm late", "red"))
    assert any("timed_out via timeout: rm late" in r.getMessage() for r in caplog.records)


def test_routes_pass_their_surface():
    app_src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    edge_src = (ROOT / "tower" / "edge.py").read_text(encoding="utf-8")
    assert 'surface="tower"' in app_src
    assert 'surface="edge"' in edge_src


# ── A1.4 the process channel can say it cannot ask ────────────────

class _NoOwners:
    def conv_for(self, ext):
        return None


def _process_channel():
    from harness.channel_host import ProcessChannel
    return ProcessChannel("fx", ["true"], {}, None, _NoOwners(), respond=None)


def test_process_channel_without_conversation_cannot_ask():
    ch = _process_channel()
    ch.connected = lambda: True
    sent = []

    async def notify(method, params):
        sent.append(method)
    ch.notify = notify
    assert run(ch.ask_approval_outcome("rm p", "red")) == "cannot_ask"
    assert run(ch.ask_approval("rm p", "red")) is False
    assert sent == []


def test_disconnected_process_channel_cannot_ask():
    ch = _process_channel()
    ch.connected = lambda: False
    assert run(ch.ask_approval_outcome("rm q", "red")) == "cannot_ask"


# ── A1.7 the agent asks one way ───────────────────────────────────

class _Agent:
    def __init__(self, hub=None, callback=None):
        self.channels = hub
        self.approval_callback = callback


def _ask_human(agent, progress):
    from harness.agent import ask_human
    return run(ask_human(agent, "rm h", "red", progress))


def test_scheduler_turn_reaches_the_chat_channel():
    """progress is a plain heartbeat (scheduler, wake, drone): Discord is asked."""
    ch = OutcomeChannel("discord", outcome="allowed", delay=0.02)
    beats = []
    assert _ask_human(_Agent(_hub(ch)), lambda ev: beats.append(ev)) == "allowed"
    assert ch.asked == [("rm h", "red")]


def test_chat_turn_is_pending_for_tower_and_edge():
    ch = OutcomeChannel("discord", outcome="denied", delay=0.3)
    seen = {}

    async def main():
        from harness.agent import ask_human
        task = asyncio.ensure_future(ask_human(_Agent(_hub(ch)), "rm c", "red", None))
        await asyncio.sleep(0.1)
        seen["pending"] = [p["command"] for p in ui_approval.pending()]
        return await task

    assert run(main()) == "denied"
    assert seen["pending"] == ["rm c"]


def test_console_when_no_pipe_and_no_channel():
    called = []

    async def console(cmd, tier):
        called.append(cmd)
        return True

    assert _ask_human(_Agent(_hub(), console), None) == "allowed"
    assert called == ["rm h"]


def test_no_surface_at_all():
    assert _ask_human(_Agent(None, None), None) == "no_surface"


def test_both_red_gates_use_ask_human():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    assert src.count("ask_human(self,") >= 2
