"""PROTECTED — job recall-wire-1 (docs/SPEC_palace_convoy.md §2).

The tool loop files what each palace_search recalled under the turn that asked,
and the Tower serves it read-only. Needs job recall-ledger-1 applied first."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.recall_trace import RecallLedger  # noqa: E402

HITS = [{"id": "d1", "wing": "agent", "room": "garden", "hall": "projects", "distance": 0.21},
        {"id": "d2", "wing": "agent", "room": "letters", "hall": "people", "distance": 0.4}]


def test_execute_tool_hands_recall_hits_to_the_caller(monkeypatch):
    from harness import palace, tools
    seen = {}

    def fake_search(**kw):
        seen.update(kw)
        if kw.get("on_hits"):
            kw["on_hits"](HITS)
        return "found"
    monkeypatch.setattr(palace, "search", fake_search)
    got = []
    out = asyncio.run(tools.execute_tool("palace_search", {"query": "kettle"}, on_recall=got.append))
    assert out == "found" and got == [HITS] and seen["query"] == "kettle"
    # without a listener nothing changes
    assert asyncio.run(tools.execute_tool("palace_search", {"query": "kettle"})) == "found"


def _agent(tmp_path, mk, mm):
    """An agent whose provider asks for one palace_search, then finishes."""
    mm.return_value.memory_dir = tmp_path
    mm.return_value.build_system_blocks.return_value = [{"type": "text", "text": "soul"}]
    block = SimpleNamespace(type="tool_use", name="palace_search", input={"query": "kettle"}, id="tu_1")
    calls = iter([
        SimpleNamespace(stop_reason="tool_use", content=[block], usage=None),
        SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="done")], usage=None)])

    async def fake_create(**kwargs):
        return next(calls)
    provider = MagicMock()
    provider.complete = fake_create
    mk.return_value = provider
    from harness.agent import GaladrielAgent
    return GaladrielAgent(api_key="test", config_dir=str(tmp_path), memory_dir=str(tmp_path))


def test_agent_files_the_recall_under_the_turn_and_channel(tmp_path):
    with patch("harness.agent.make_provider") as mk, patch("harness.agent.MemoryManager") as mm, \
         patch("harness.agent.execute_tool") as ex:
        async def fake_exec(*a, **k):
            if k.get("on_recall"):
                k["on_recall"](HITS)
            return "found"
        ex.side_effect = fake_exec
        agent = _agent(tmp_path, mk, mm)
        assert isinstance(agent.recall, RecallLedger)
        asyncio.run(agent.respond("where is the kettle", channel_id="tower", turn_id="turn_abc"))
    got = RecallLedger(tmp_path).read_turn("turn_abc")
    assert len(got) == 1
    assert got[0]["channel"] == "tower" and got[0]["query"] == "kettle" and got[0]["hits"] == HITS


def test_a_failing_ledger_never_breaks_the_turn(tmp_path):
    with patch("harness.agent.make_provider") as mk, patch("harness.agent.MemoryManager") as mm, \
         patch("harness.agent.execute_tool") as ex:
        async def fake_exec(*a, **k):
            if k.get("on_recall"):
                k["on_recall"](HITS)
            return "found"
        ex.side_effect = fake_exec
        agent = _agent(tmp_path, mk, mm)
        agent.recall = MagicMock()
        agent.recall.record.side_effect = RuntimeError("disk full")
        out = asyncio.run(agent.respond("where is the kettle", channel_id="tower", turn_id="turn_x"))
    assert "done" in str(out)


# ── the Tower ──────────────────────────────────────────────────────────────

def _client():
    from tower.app import create_tower
    root = Path(tempfile.mkdtemp(prefix="ae-recall-"))
    (root / "config").mkdir()
    (root / "memory").mkdir()
    agent = MagicMock()
    agent.memory.config_dir = str(root / "config")
    agent.memory.memory_dir = str(root / "memory")
    agent.recall = RecallLedger(root / "memory")
    return agent, create_tower(agent=agent, scheduler=None).test_client()


def test_api_recall_serves_one_turn():
    agent, client = _client()
    agent.recall.record(turn="t1", channel="tower", query="kettle", hits=HITS)
    body = client.get("/api/recall?turn=t1").get_json()
    assert body["turn"] == "t1" and len(body["recalls"]) == 1
    assert body["recalls"][0]["hits"] == HITS and body["recalls"][0]["query"] == "kettle"
    assert client.get("/api/recall?turn=unknown").get_json() == {"turn": "unknown", "recalls": []}
    assert client.get("/api/recall").status_code == 400
    assert client.post("/api/recall?turn=t1").status_code == 405


def test_api_recall_dreams_is_reflection_only_ids_only(monkeypatch):
    monkeypatch.setenv("AEDELGARD_STEWARD_DREAMER", "1")
    agent, client = _client()
    agent.recall.record(turn="t1", channel="tower", query="kettle", hits=HITS)
    agent.recall.record(turn="r1", channel="reflection", query="a private thought", hits=HITS)
    agent.recall.record(turn="r1", channel="reflection", query="and another", hits=HITS[:1])
    agent.recall.record(turn="r2", channel="reflection", query="later", hits=HITS[1:])
    body = client.get("/api/recall/dreams").get_json()
    # one entry per reflection turn, newest first; a turn's ids in the order recalled
    assert [(d["turn"], d["ids"]) for d in body["dreams"]] == [("r2", ["d2"]), ("r1", ["d1", "d2", "d1"])]
    assert all(set(d) == {"turn", "ts", "ids"} for d in body["dreams"])
    assert "private" not in json.dumps(body) and "query" not in json.dumps(body)
    assert client.post("/api/recall/dreams").status_code == 405
