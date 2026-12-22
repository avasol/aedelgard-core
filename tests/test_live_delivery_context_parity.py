"""Live conversation parity for local scheduler/herald deliveries.

Field wound 2026-12-21: after a body restart, five unsolicited deliveries
(boot herald, GitHub wakes, goodnight routine) were filed into the disk journal
under ``channel="tower"`` via ``deliver_local()`` without updating in-memory
``agent.conversations["tower"]``. Until the NEXT restart ran
``replay_journal()``, the live ``tower`` prompt lacked every message the body
and scheduler had just sent.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from harness import code_health
from harness import events as _events
import harness.agent as ag
from harness.channels import ChannelHub, deliver_local
from harness.journal import ConversationJournal
from harness.journal_replay import replay_journal
from harness.scheduler import Scheduler

ROOT = Path(__file__).resolve().parents[1]


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _make_agent(tmp_path: Path):
    mem_dir = tmp_path / "memory"
    mem_dir.mkdir(parents=True, exist_ok=True)
    a = object.__new__(ag.MindAgent)
    a.journal = ConversationJournal(mem_dir)
    a.memory = SimpleNamespace(memory_dir=str(mem_dir), config_dir=str(tmp_path / "config"))
    a.working_dir = str(tmp_path)
    a.model = "test-model"
    a.conversations = {}
    a._running_turns = set()
    a._running_channels = {}
    a._halted_turns = set()
    a._turn_plans = {}
    a.last_media = {}
    return a


def test_deliver_local_appends_to_live_agent_conversations_immediately(tmp_path):
    agent = _make_agent(tmp_path)
    agent._get_messages("tower").append({"role": "user", "content": "status check"})
    agent.journal.append("user", "status check", channel="tower", meta={"turn": "t0"})
    agent._get_messages("tower").append({"role": "assistant", "content": "all green"})
    agent.journal.append("assistant", "all green", channel="tower", meta={"turn": "t0"})

    text = _events.apply("github", "PR #42 checks green")
    ok = deliver_local(
        agent.journal, text, event="github", channel="tower",
        model="test-model", agent=agent,
    )
    assert ok is True
    assert agent.conversations["tower"][-1] == {
        "role": "assistant",
        "content": text,
    }

    # Exact parity with a cold-boot replay over the same journal.
    replayed = _make_agent(tmp_path)
    replayed.journal = agent.journal
    replay_journal(replayed)
    assert agent.conversations["tower"] == replayed.conversations["tower"]


def test_channel_hub_and_scheduler_wiring_keep_live_tower_parity(tmp_path):
    agent = _make_agent(tmp_path)
    hub = ChannelHub(
        journal_getter=lambda: agent.journal,
        agent_getter=lambda: agent,
    )
    agent.channels = hub

    # 1. Boot herald path: first attempt journals, retry with journal=False does not duplicate.
    _run(hub.deliver("Mind 1.30.8 is awake", event="boot", journal=True))
    _run(hub.deliver("Mind 1.30.8 is awake", event="boot", journal=False))
    assert len(agent.conversations["tower"]) == 1
    assert agent.conversations["tower"][0] == {
        "role": "assistant",
        "content": _events.apply("boot", "Mind 1.30.8 is awake"),
    }

    # 2. Scheduler default hub fallback (when hub is omitted) also wires agent parity.
    sched = Scheduler(
        agent=agent,
        config_dir=str(tmp_path / "config"),
        memory_dir=str(tmp_path / "memory"),
    )
    assert _run(sched._deliver("Peaceful good night.", channel_id="goodnight")) is True
    assert len(agent.conversations["tower"]) == 2
    assert agent.conversations["tower"][1] == {
        "role": "assistant",
        "content": _events.apply("goodnight", "Peaceful good night."),
    }

    # 3. Conversation-scoped local delivery updates ONLY that conversation, never tower.
    receipt = _run(hub.deliver_receipt(
        "Scoped thread reply", event="heartbeat", target=None, conversation="thread-9",
    ))
    assert receipt["local_recorded"] is True
    assert len(agent.conversations["tower"]) == 2
    assert agent.conversations["thread-9"] == [
        {"role": "assistant", "content": _events.apply("heartbeat", "Scoped thread reply")},
    ]


def test_broken_journal_does_not_mutate_live_conversations(tmp_path):
    class BrokenJournal:
        def append(self, *args, **kwargs):
            raise OSError("disk full")

    agent = _make_agent(tmp_path)
    ok = deliver_local(
        BrokenJournal(), "Should not land", event="github",
        channel="tower", agent=agent,
    )
    assert ok is False
    assert agent.conversations.get("tower", []) == []


def test_deliver_local_defers_while_channel_turn_is_live_and_flushes_after_turn(
    tmp_path, monkeypatch
):
    agent = _make_agent(tmp_path)
    mid_turn_snapshot = []

    async def fake_respond_inner(
        self, user_message, channel_id="default", progress=None,
        turn_id=None, origin="user",
    ):
        msgs = self._get_messages(channel_id)
        msgs.append({"role": "user", "content": user_message})
        # Simulate mid-cascade state: assistant emitted a tool_use awaiting tool_result.
        msgs.append({
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "tu_1", "name": "read_file", "input": {}}],
        })
        # While this tower turn is live, an unsolicited notice is delivered to tower.
        ok = deliver_local(
            self.journal, "Mid-turn notice", event="github",
            channel="tower", agent=self,
        )
        assert ok is True
        # Must NOT splice between tool_use and its upcoming tool_result!
        mid_turn_snapshot.extend(list(msgs))
        msgs.append({
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": "ok"}],
        })
        msgs.append({"role": "assistant", "content": "Turn reply"})
        return "Turn reply"

    monkeypatch.setattr(ag.MindAgent, "_respond_inner", fake_respond_inner)
    reply = _run(agent.respond("check file", channel_id="tower", turn_id="turn-live"))
    assert "Turn reply" in reply

    # During the turn, the last message remained the assistant tool_use block.
    assert mid_turn_snapshot[-1]["role"] == "assistant"
    assert isinstance(mid_turn_snapshot[-1]["content"], list)

    # Immediately upon turn completion, the deferred local delivery flushed to the tail.
    assert agent.conversations["tower"][-2] == {"role": "assistant", "content": "Turn reply"}
    assert agent.conversations["tower"][-1] == {"role": "assistant", "content": "Mid-turn notice"}


def test_clear_history_discards_any_deferred_deliveries_for_that_channel(tmp_path):
    agent = _make_agent(tmp_path)
    agent._running_turns.add("t-busy")
    agent._running_channels["t-busy"] = "tower"

    assert deliver_local(
        agent.journal, "Notice before clear", event="github",
        channel="tower", agent=agent,
    ) is True
    assert agent.conversations.get("tower", []) == []

    agent.clear_history("tower")
    agent._running_turns.discard("t-busy")
    agent._running_channels.pop("t-busy", None)

    # Clearing the thread drops queued pre-clear notices for that channel.
    from harness import journal_replay as _jr
    flush = getattr(_jr, "flush_deferred_deliveries", None)
    if callable(flush):
        flush(agent, "tower")
    assert agent.conversations.get("tower", []) == []


def test_code_health_ratchet_passes():
    res = code_health.check_tree(ROOT)
    assert res["ok"], f"code_health violations: {res['violations']}"
