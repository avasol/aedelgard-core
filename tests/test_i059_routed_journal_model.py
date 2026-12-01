"""Acceptance tests for I-059: Scheduler._deliver uses actual routed/fallback spoken model."""
from __future__ import annotations

import asyncio
import inspect
import json
from types import SimpleNamespace

from harness.agent import GaladrielAgent as _Agent
from harness.channels import ChannelHub
from harness.journal import ConversationJournal
from harness.scheduler import Scheduler


def _read_entries(journal: ConversationJournal) -> list[dict]:
    entries = []
    for p in sorted(journal.dir.glob("*.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entries.append(json.loads(line))
    return entries


def test_agent_spoken_model_tracks_per_channel_and_falls_back_to_primary():
    ag = _Agent.__new__(_Agent)
    ag.model = "test-model-primary"

    # Before any turn is recorded, falls back to primary model
    assert ag.spoken_model("heartbeat") == "test-model-primary"

    # Recording a routed/fallback model for one channel does not clobber another
    ag._record_spoken_model("heartbeat", "test-model-economy")
    ag._record_spoken_model("goodnight", "test-model-supreme")
    assert ag.spoken_model("heartbeat") == "test-model-economy"
    assert ag.spoken_model("goodnight") == "test-model-supreme"
    assert ag.spoken_model("morning") == "test-model-primary"


def test_scheduler_deliver_prefers_agent_spoken_model_over_primary(tmp_path):
    journal = ConversationJournal(tmp_path)
    hub = ChannelHub(journal_getter=lambda: journal)

    ag = SimpleNamespace(
        model="test-model-primary",
        spoken_model=lambda ch=None: "test-model-economy" if ch == "heartbeat" else "test-model-primary",
    )

    sched = Scheduler.__new__(Scheduler)
    sched.hub = hub
    sched.agent = ag

    asyncio.run(sched._deliver("Heartbeat all green.", channel_id="heartbeat"))
    entries = _read_entries(journal)
    assert len(entries) == 1
    assert entries[0]["meta"]["origin"] == "scheduler"
    assert entries[0]["meta"]["model"] == "test-model-economy"


def test_scheduler_deliver_explicit_none_omits_model_for_body_authored_notices(tmp_path):
    journal = ConversationJournal(tmp_path)
    hub = ChannelHub(journal_getter=lambda: journal)

    ag = SimpleNamespace(
        model="test-model-primary",
        spoken_model=lambda ch=None: "test-model-primary",
    )

    sched = Scheduler.__new__(Scheduler)
    sched.hub = hub
    sched.agent = ag

    asyncio.run(sched._deliver("Waking up now.", channel_id="wake", model=None))
    entries = _read_entries(journal)
    assert len(entries) == 1
    assert entries[0]["meta"]["origin"] == "scheduler"
    assert "model" not in entries[0]["meta"]


def test_scheduler_deliver_still_falls_back_to_agent_model_when_no_spoken_model_method():
    captured: list[dict] = []

    class _FakeHub:
        async def deliver(self, message, event=None, presented=True, journal=True, model=None):
            captured.append({"event": event, "model": model})
            return ["tower"]

    sched = Scheduler.__new__(Scheduler)
    sched.hub = _FakeHub()
    sched.agent = SimpleNamespace(model="test-model-legacy")

    asyncio.run(sched._deliver("Legacy agent notice.", channel_id="morning"))
    assert captured == [{"event": "morning", "model": "test-model-legacy"}]


def test_scheduler_wake_loop_eager_delivery_passes_model_none():
    from harness import wake_control

    loop_src = inspect.getsource(Scheduler._wake_loop)
    assert "run_wake_loop" in loop_src
    helper_src = inspect.getsource(wake_control.run_wake_loop)
    assert "_resolve_wake_eager" in helper_src
    assert "model=None" in helper_src


def test_agent_respond_inner_records_spoken_model():
    src = inspect.getsource(_Agent._respond_inner)
    assert "_record_spoken_model" in src


def test_scheduler_deliver_survives_module_reload():
    """Reloading harness.scheduler must not break the _MODEL_UNSET default sentinel."""
    import importlib
    import harness.scheduler as sched_mod

    pre_reload_cls = sched_mod.Scheduler
    importlib.reload(sched_mod)

    captured: list[dict] = []

    class _FakeHub:
        async def deliver(self, message, event=None, presented=True, journal=True, model=None):
            captured.append({"event": event, "model": model})
            return ["tower"]

    sched = pre_reload_cls.__new__(pre_reload_cls)
    sched.hub = _FakeHub()
    sched.agent = SimpleNamespace(
        model="test-model-primary",
        spoken_model=lambda ch=None: "test-model-routed",
    )

    asyncio.run(sched._deliver("After reload.", channel_id="heartbeat"))
    assert captured == [{"event": "heartbeat", "model": "test-model-routed"}]
