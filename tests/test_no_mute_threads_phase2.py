"""No-Mute-Threads Phase 2: approval keepalive, timeout cap, cancellation, and
transactional in-memory history rollback on unhandled provider error.

Covers:
1. ui_approval.ask_everywhere: explicit ``timeout_seconds`` override and clean
   ``CancelledError`` teardown (cancels future, removes pending gate, records
   ``"cancelled"`` in ``closed()`` rather than ``"answered_elsewhere"``).
2. agent.ask_human: when a watchdog pipe (``progress_is_surface(progress) is False``)
   runs alongside an asking hub, forward ONLY ``approval_tick`` keepalives to
   ``progress`` (never card events) and cap ``timeout_seconds`` strictly below
   ``_agent_deadline``'s 1800s ceiling (<= 600s, respecting shorter env bounds).
3. GaladrielAgent.respond: snapshot in-memory conversation history before
   appending the user message; if the turn exits via an unhandled exception or
   ``CancelledError`` before committing a reply, roll back the in-memory list
   to its pre-turn state while keeping the append-only disk journal intact.
4. Scheduler._send_agent_message: when ``_agent_deadline`` abandons a non-drone
   scheduled turn (returns ``None``), deliver a body-authored timeout notice
   instead of failing silently; leave ``channel_id == "drone"`` to the
   deduplicated drone-bell stalled notice.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from harness import agent as agent_mod
from harness import ui_approval
from harness.agent import GaladrielAgent, ask_human, watchdog_progress
from harness.channels import ChannelHub
from harness.scheduler import Scheduler


class _StubAskingHub(ChannelHub):
    """Minimal ChannelHub subclass whose can_ask() is True."""

    def __init__(self, *, answer: str = "allowed", delay: float = 0.0):
        super().__init__()
        self._answer = answer
        self._delay = delay

    def can_ask(self) -> bool:
        return True

    def asking_channels(self):
        hub = self

        class _Chan:
            name = "stub-chat"

            async def ask_approval_outcome(self, command, tier, source=""):
                if hub._delay:
                    await asyncio.sleep(hub._delay)
                return hub._answer

        return [_Chan()]


# ── 1. ui_approval.ask_everywhere: timeout_seconds + cancellation ──────────────


def test_ask_everywhere_respects_timeout_seconds_override(monkeypatch):
    monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", "30")
    t0 = time.monotonic()
    outcome = asyncio.run(
        ui_approval.ask_everywhere(
            "rm -rf /tmp/nonexistent",
            "red",
            emit=None,
            hub=None,
            timeout_seconds=0.05,
        )
    )
    elapsed = time.monotonic() - t0
    assert outcome == "timed_out"
    assert elapsed < 1.0


def test_ask_everywhere_cancellation_cleans_up_pending_and_records_cancelled(
    monkeypatch,
):
    monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", "30")

    async def _run():
        before_pending = set(ui_approval._pending.keys())
        task = asyncio.create_task(
            ui_approval.ask_everywhere(
                "aws ec2 stop-instances --instance-ids i-000000",
                "red",
                emit=None,
                hub=None,
                timeout_seconds=60.0,
            )
        )
        # Wait until the gate registers in _pending
        for _ in range(50):
            new_ids = set(ui_approval._pending.keys()) - before_pending
            if new_ids:
                break
            await asyncio.sleep(0.01)
        assert new_ids, "gate should have registered in _pending"
        approval_id = next(iter(new_ids))
        fut = ui_approval._pending[approval_id]["fut"]

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert approval_id not in ui_approval._pending
        assert fut.cancelled()
        closed_entry = ui_approval._closed.get(approval_id)
        assert closed_entry is not None
        assert closed_entry[0] == "cancelled"

    asyncio.run(_run())


# ── 2. agent.ask_human: watchdog approval_tick forwarding + timeout cap ──────


def test_ask_human_watchdog_pipe_receives_approval_tick_only(monkeypatch):
    monkeypatch.setattr(ui_approval, "_TICK_SECONDS", 0.02)
    ticks: list[dict] = []

    def _beat(*args, **kwargs):
        ticks.append({"args": args, "kwargs": kwargs})

    pipe = watchdog_progress(_beat)
    hub = _StubAskingHub(answer="allowed", delay=0.08)
    fake_agent = SimpleNamespace(channels=hub, approval_callback=None)

    outcome = asyncio.run(
        ask_human(fake_agent, "aws ec2 stop-instances --instance-ids i-123", "red", pipe, source="heartbeat")
    )
    assert outcome == "allowed"
    assert len(ticks) >= 1, "watchdog pipe must receive approval_tick keepalives"
    for ev in ticks:
        payload = ev["args"][0] if (ev["args"] and isinstance(ev["args"][0], dict)) else ev["kwargs"]
        assert payload.get("type") == "approval_tick", (
            f"watchdog pipe must only receive approval_tick keepalives, got {ev}"
        )


def test_ask_human_watchdog_pipe_caps_timeout_below_deadline(monkeypatch):
    captured: dict = {}

    async def _fake_ask_everywhere(command, tier, emit=None, hub=None, card=None, **kw):
        captured["emit"] = emit
        captured["timeout_seconds"] = kw.get("timeout_seconds")
        return "allowed"

    monkeypatch.setattr(ui_approval, "ask_everywhere", _fake_ask_everywhere)
    monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", "30")

    pipe = watchdog_progress(lambda *a, **k: None)
    hub = _StubAskingHub()
    fake_agent = SimpleNamespace(channels=hub, approval_callback=None)

    outcome = asyncio.run(
        ask_human(fake_agent, "aws ec2 stop-instances --instance-ids i-123", "red", pipe, source="heartbeat")
    )
    assert outcome == "allowed"
    assert captured["emit"] is not None
    assert captured["timeout_seconds"] is not None
    assert 0 < captured["timeout_seconds"] <= 600.0
    assert captured["timeout_seconds"] < 1800.0

    # Shorter explicit APPROVAL_TIMEOUT_MINUTES must still be respected.
    monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", "2")
    captured.clear()
    asyncio.run(
        ask_human(fake_agent, "aws ec2 stop-instances --instance-ids i-123", "red", pipe, source="heartbeat")
    )
    assert captured["timeout_seconds"] == pytest.approx(120.0)


def test_ask_human_surface_pipe_forwards_all_events_without_watchdog_cap(monkeypatch):
    captured: dict = {}

    async def _fake_ask_everywhere(command, tier, emit=None, hub=None, card=None, **kw):
        captured["timeout_seconds"] = kw.get("timeout_seconds")
        if emit is not None:
            await emit(type="approval_request", approval_id="a1")
            await emit(type="approval_tick", approval_id="a1")
            await emit(type="approval_resolved", approval_id="a1")
        return "allowed"

    monkeypatch.setattr(ui_approval, "ask_everywhere", _fake_ask_everywhere)
    events: list[str] = []

    def _surface_pipe(**ev):
        events.append(ev.get("type", ""))

    fake_agent = SimpleNamespace(channels=None, approval_callback=None)
    outcome = asyncio.run(
        ask_human(fake_agent, "rm -rf /tmp/x", "red", _surface_pipe, source="tower")
    )
    assert outcome == "allowed"
    assert events == ["approval_request", "approval_tick", "approval_resolved"]
    assert captured["timeout_seconds"] is None


# ── 3. GaladrielAgent.respond: transactional in-memory rollback ──────────────


def _make_minimal_agent(tmp_path, provider):
    cfg = tmp_path / "config"
    mem = tmp_path / "memory"
    cfg.mkdir()
    mem.mkdir()
    (cfg / "SOUL.md").write_text("Test mind.", encoding="utf-8")
    ag = GaladrielAgent(
        api_key="test-key",
        model="test-model",
        config_dir=str(cfg),
        memory_dir=str(mem),
        working_dir=str(tmp_path),
    )
    ag.provider = provider
    return ag


def test_respond_rolls_back_in_memory_messages_on_provider_error_keeping_journal(
    tmp_path, monkeypatch
):
    class _FailingProvider:
        name = "test"
        supports_caching = False

        async def complete(self, **kwargs):
            raise RuntimeError("HTTP 402: prepayment credits are depleted")

    ag = _make_minimal_agent(tmp_path, _FailingProvider())
    monkeypatch.setattr(ag, "_maybe_rollover", lambda *a, **k: False)
    ag.conversations["reflection"] = [
        {"role": "user", "content": "prior turn"},
        {"role": "assistant", "content": "prior reply"},
    ]
    before = list(ag.conversations["reflection"])

    with pytest.raises(RuntimeError, match="402"):
        asyncio.run(ag.respond("[SYSTEM:REFLECTION] tick 1", channel_id="reflection"))

    # In-memory history rolled back cleanly — no stranded user message
    assert ag.conversations["reflection"] == before

    # Disk journal still recorded the inbound user message
    journal_files = list((tmp_path / "memory" / "journal").glob("*.jsonl"))
    assert journal_files, "append-only journal must still record the user entry"
    joined = "\n".join(p.read_text(encoding="utf-8") for p in journal_files)
    assert "[SYSTEM:REFLECTION] tick 1" in joined


def test_respond_rolls_back_in_memory_messages_on_cancellation(tmp_path, monkeypatch):
    class _SlowProvider:
        name = "test"
        supports_caching = False

        async def complete(self, **kwargs):
            await asyncio.sleep(60)

    ag = _make_minimal_agent(tmp_path, _SlowProvider())
    monkeypatch.setattr(ag, "_maybe_rollover", lambda *a, **k: False)
    ag.conversations["heartbeat"] = [
        {"role": "user", "content": "old"},
        {"role": "assistant", "content": "old reply"},
    ]
    before = list(ag.conversations["heartbeat"])

    async def _run():
        task = asyncio.create_task(
            ag.respond("[SYSTEM:HEARTBEAT] check", channel_id="heartbeat")
        )
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run())
    assert ag.conversations["heartbeat"] == before


def test_respond_commits_messages_on_success(tmp_path, monkeypatch):
    class _OkProvider:
        name = "test"
        supports_caching = False

        async def complete(self, **kwargs):
            from anthropic.types import TextBlock
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[TextBlock(type="text", text="all clear")],
                usage=SimpleNamespace(
                    input_tokens=10,
                    output_tokens=5,
                    cache_creation_input_tokens=0,
                    cache_read_input_tokens=0,
                ),
            )

    ag = _make_minimal_agent(tmp_path, _OkProvider())
    monkeypatch.setattr(ag, "_maybe_rollover", lambda *a, **k: False)
    reply = asyncio.run(ag.respond("hello", channel_id="tower"))
    assert reply == "all clear"
    msgs = ag.conversations["tower"]
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user"
    assert msgs[1]["role"] == "assistant"


# ── 4. Scheduler._send_agent_message: timeout body-authored notice ───────────


def test_send_agent_message_notifies_on_non_drone_deadline_timeout(monkeypatch):
    from harness import scheduler as sched_mod

    async def _fake_deadline(coro, *args, **kwargs):
        coro.close()
        return None

    monkeypatch.setattr(sched_mod, "_agent_deadline", _fake_deadline)

    s = object.__new__(Scheduler)
    s.agent = SimpleNamespace(respond=AsyncMock(return_value="never"))
    s.hub = None
    delivered: list[tuple[str, str]] = []

    async def _deliver(text, channel_id="default"):
        delivered.append((channel_id, text))
        return True

    s._deliver = _deliver
    ok = asyncio.run(Scheduler._send_agent_message(s, "hi", channel_id="heartbeat"))
    assert ok is False
    assert s._last_send_error_kind == "error"
    assert s._last_send_error_text
    assert len(delivered) == 1
    assert delivered[0][0] == "heartbeat"
    assert "heartbeat" in delivered[0][1]
    assert "timed out" in delivered[0][1].lower()


def test_send_agent_message_does_not_double_notify_drone_on_timeout(monkeypatch):
    from harness import scheduler as sched_mod

    async def _fake_deadline(coro, *args, **kwargs):
        coro.close()
        return None

    monkeypatch.setattr(sched_mod, "_agent_deadline", _fake_deadline)

    s = object.__new__(Scheduler)
    s.agent = SimpleNamespace(respond=AsyncMock(return_value="never"))
    s.hub = None
    delivered: list[tuple[str, str]] = []

    async def _deliver(text, channel_id="default"):
        delivered.append((channel_id, text))
        return True

    s._deliver = _deliver
    ok = asyncio.run(Scheduler._send_agent_message(s, "review", channel_id="drone"))
    assert ok is False
    assert delivered == [], "drone timeouts are notified once via _drone_bell_loop"


def test_a_rolled_back_turn_stays_rolled_back_after_a_restart(tmp_path, monkeypatch):
    """Memory and journal must agree: the rollback drops the stranded user
    message from memory, so the journal replay on the next boot must drop it
    too — while the journal itself keeps the verbatim row (append-only)."""
    class _FailingProvider:
        name = "test"
        supports_caching = False

        async def complete(self, **kwargs):
            raise RuntimeError("HTTP 503: upstream unavailable")

    ag = _make_minimal_agent(tmp_path, _FailingProvider())
    monkeypatch.setattr(ag, "_maybe_rollover", lambda *a, **k: False)
    for n in (1, 2):
        with pytest.raises(RuntimeError, match="503"):
            asyncio.run(ag.respond(f"[SYSTEM:REFLECTION] tick {n}", channel_id="reflection"))
    assert ag.conversations.get("reflection", []) == []

    joined = "\n".join(p.read_text(encoding="utf-8")
                       for p in (tmp_path / "memory" / "journal").glob("*.jsonl"))
    assert "tick 1" in joined and "tick 2" in joined          # the record is kept

    reborn = GaladrielAgent(api_key="test-key", model="test-model",   # the next boot
                            config_dir=str(tmp_path / "config"),
                            memory_dir=str(tmp_path / "memory"),
                            working_dir=str(tmp_path))
    assert reborn.conversations.get("reflection", []) == []   # replay agrees with memory
