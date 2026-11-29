"""PROTECTED — job brain-timeline-1 (docs/SPEC_palace_convoy.md §9).

One memory, many brains: which model carried each stretch of the conversation.
The journal learns each reply's model; a pure function folds them into segments."""
from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.journal import ConversationJournal  # noqa: E402


def _item(ts, model, role="assistant", channel="tower"):
    meta = {"turn": "t" + ts[-2:]}
    if model:
        meta["model"] = model
    return {"ts": f"2026-04-01T10:00:{ts}+00:00", "role": role, "channel": channel, "content": "x", "meta": meta}


def test_segments_fold_consecutive_replies_by_the_same_model():
    from harness.brain_timeline import segments
    items = [_item("01", "opus"), _item("02", None, role="user"), _item("03", "opus"),
             _item("04", "sonnet"), _item("05", "opus"), _item("06", "opus")]
    assert segments(items) == [
        {"model": "opus", "from": items[0]["ts"], "to": items[2]["ts"], "turns": 2},
        {"model": "sonnet", "from": items[3]["ts"], "to": items[3]["ts"], "turns": 1},
        {"model": "opus", "from": items[4]["ts"], "to": items[5]["ts"], "turns": 2},
    ]


def test_segments_are_honest_about_replies_with_no_recorded_model():
    from harness.brain_timeline import segments
    items = [_item("02", None), _item("01", None), _item("03", "opus")]            # unsorted on purpose
    got = segments(items)
    assert [(s["model"], s["turns"]) for s in got] == [(None, 2), ("opus", 1)]
    assert got[0]["from"].endswith("10:00:01+00:00")
    assert segments([]) == [] and segments([_item("01", "x", role="user")]) == []


def test_timeline_reads_the_journal_one_channel_at_a_time(tmp_path):
    from harness.brain_timeline import timeline
    j = ConversationJournal(tmp_path)
    j.append("user", "hello", channel="tower")
    j.append("assistant", "a", channel="tower", meta={"turn": "t1", "model": "opus"})
    j.append("assistant", "b", channel="heartbeat", meta={"turn": "t2", "model": "haiku"})
    j.append("assistant", "c", channel="tower", meta={"turn": "t3", "model": "sonnet"})
    j.append("assistant", "d", channel="tower", meta={"turn": "t4"})
    t = timeline(j, channel="tower")
    assert [(s["model"], s["turns"]) for s in t["segments"]] == [("opus", 1), ("sonnet", 1), (None, 1)]
    assert (t["turns"], t["unrecorded"], t["models"]) == (3, 1, ["opus", "sonnet"])
    assert [s["model"] for s in timeline(j)["segments"]] == ["opus", "haiku", "sonnet", None]   # every channel


def _agent(tmp_path, mk, mm):
    mm.return_value.memory_dir = tmp_path
    mm.return_value.build_system_blocks.return_value = [{"type": "text", "text": "soul"}]

    async def fake_create(**kwargs):
        return SimpleNamespace(stop_reason="end_turn", usage=None,
                               content=[SimpleNamespace(type="text", text="done")])
    provider = MagicMock()
    provider.complete = fake_create
    mk.return_value = provider
    from harness.agent import GaladrielAgent
    return GaladrielAgent(api_key="test", config_dir=str(tmp_path), memory_dir=str(tmp_path))


def test_the_agent_journals_which_model_answered(tmp_path):
    with patch("harness.agent.make_provider") as mk, patch("harness.agent.MemoryManager") as mm:
        agent = _agent(tmp_path, mk, mm)
        agent.model = "test-brain-1"
        asyncio.run(agent.respond("hello", channel_id="tower", turn_id="turn_abc"))
    replies = [i for i in ConversationJournal(tmp_path).items_since() if i["role"] == "assistant"]
    assert replies and replies[-1]["meta"]["turn"] == "turn_abc"
    assert replies[-1]["meta"]["model"] == "test-brain-1"


def test_route_serves_the_timeline_read_only():
    from tower.app import create_tower
    root = Path(tempfile.mkdtemp(prefix="ae-brain-"))
    (root / "config").mkdir()
    (root / "memory").mkdir()
    agent = MagicMock()
    agent.memory.config_dir, agent.memory.memory_dir = str(root / "config"), str(root / "memory")
    agent.journal = ConversationJournal(root / "memory")
    agent.journal.append("assistant", "a", channel="tower", meta={"turn": "t1", "model": "opus"})
    agent.journal.append("assistant", "b", channel="tower", meta={"turn": "t2", "model": "sonnet"})
    client = create_tower(agent=agent, scheduler=None).test_client()
    body = client.get("/api/brain/timeline").get_json()
    assert [s["model"] for s in body["segments"]] == ["opus", "sonnet"] and body["turns"] == 2
    assert client.post("/api/brain/timeline").status_code == 405
