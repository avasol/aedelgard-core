"""Scheduler deliveries record the speaking model in journal meta.model.

Every assistant reply filed by deliver_local / ChannelHub.deliver /
Scheduler._deliver carries meta["model"] when a model name is supplied so
the journal record stays complete across model swaps.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from harness.channels import ChannelHub, deliver_local
from harness.journal import ConversationJournal
from harness.scheduler import Scheduler


def _read_entries(journal: ConversationJournal) -> list[dict]:
    entries = []
    for p in sorted(journal.dir.glob("*.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entries.append(json.loads(line))
    return entries


def test_deliver_local_records_model_in_meta(tmp_path):
    journal = ConversationJournal(tmp_path)
    ok = deliver_local(
        journal,
        "Morning check complete.",
        event="morning",
        model="test-model-alpha",
    )
    assert ok is True
    entries = _read_entries(journal)
    assert len(entries) == 1
    meta = entries[0]["meta"]
    assert meta["origin"] == "scheduler"
    assert meta["model"] == "test-model-alpha"


def test_deliver_local_omits_model_when_absent(tmp_path):
    journal = ConversationJournal(tmp_path)
    ok = deliver_local(journal, "Plain notice.", event="boot")
    assert ok is True
    entries = _read_entries(journal)
    assert len(entries) == 1
    assert "model" not in entries[0]["meta"]


def test_channel_hub_deliver_forwards_model_to_journal(tmp_path):
    journal = ConversationJournal(tmp_path)
    hub = ChannelHub(journal_getter=lambda: journal)
    asyncio.run(hub.deliver("Heartbeat green.", event="heartbeat", model="test-model-beta"))
    entries = _read_entries(journal)
    assert len(entries) == 1
    assert entries[0]["meta"]["origin"] == "scheduler"
    assert entries[0]["meta"]["model"] == "test-model-beta"


def test_channel_hub_deliver_receipt_forwards_model_to_journal(tmp_path):
    journal = ConversationJournal(tmp_path)
    hub = ChannelHub(journal_getter=lambda: journal)
    receipt = asyncio.run(
        hub.deliver_receipt("Reflection done.", event="reflection", model="test-model-gamma")
    )
    assert receipt["local_recorded"] is True
    entries = _read_entries(journal)
    assert len(entries) == 1
    assert entries[0]["meta"]["model"] == "test-model-gamma"


def test_scheduler_deliver_passes_agent_model_to_hub():
    captured: list[dict] = []

    class _FakeHub:
        async def deliver(self, message, event=None, presented=True, journal=True, model=None):
            captured.append({"message": message, "event": event, "model": model})
            return ["tower"]

    sched = Scheduler.__new__(Scheduler)
    sched.hub = _FakeHub()
    sched.agent = SimpleNamespace(model="test-model-delta")
    asyncio.run(sched._deliver("Goodnight summary.", channel_id="goodnight"))
    assert len(captured) == 1
    assert captured[0]["event"] == "goodnight"
    assert captured[0]["model"] == "test-model-delta"
