"""Acceptance tests for /rollover command, MindAgent.force_rollover, and file-tool scar predicates."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from harness import commands, scar_predicates
from harness.agent import MindAgent


def test_rollover_command_registered_without_breaking_prefix_order():
    cmds = commands.registry()
    names = [c.name for c in cmds]
    assert names[:9] == [
        "new",
        "status",
        "compact",
        "soul",
        "model",
        "supreme",
        "drone",
        "runtime",
        "coms",
    ]
    assert "rollover" in names

    called = []
    ctx = SimpleNamespace(rollover=lambda: (called.append(True), "Rolled over.")[1])
    res = commands.run("/rollover", "", ctx)
    assert called == [True]
    assert res["kind"] != "unknown"
    assert "Rolled over." in str(res.get("text", "") or res.get("reply", "") or res)


def test_agent_force_rollover_rolls_warm_thread_in_place(tmp_path, monkeypatch):
    agent = MindAgent.__new__(MindAgent)
    agent.conversations = {
        "ch": [
            {"role": "user", "content": "First question about the harness."},
            {"role": "assistant", "content": "First answer with details."},
            {"role": "user", "content": "Second question about rollover."},
            {"role": "assistant", "content": "Second answer about rollover."},
            {"role": "user", "content": "Third question about status."},
            {"role": "assistant", "content": "Third answer about status."},
        ]
    }
    agent._last_turn_end = {"ch": 9999999999.0}
    agent._frozen_system = {"ch": "frozen"}
    agent.memory = SimpleNamespace(memory_dir=tmp_path / "memory")
    (tmp_path / "memory").mkdir(parents=True, exist_ok=True)
    events = []
    agent.journal = SimpleNamespace(append=lambda *a, **kw: events.append((a, kw)))
    agent._reset_channel_state = lambda ch: agent._frozen_system.pop(ch, None)

    live_ref = agent.conversations["ch"]
    info = agent.force_rollover("ch")

    assert info is not None
    assert info["carried_exchanges"] == 2
    assert agent.conversations["ch"] is live_ref
    assert live_ref[0]["content"][0]["text"].startswith("[SYSTEM:ROLLOVER]")
    assert "ch" not in agent._frozen_system
    assert events and events[0][0][1].startswith("[rollover]")


def test_agent_file_tool_gate_blocks_when_scar_predicate_fails(tmp_path, monkeypatch):
    seen_calls = []

    def fake_evaluate(command="", *, data_root, working_dir=None, tool="run_shell", file_path=None, content=None):
        seen_calls.append(
            {"tool": tool, "file_path": str(file_path), "content": content, "data_root": Path(data_root)}
        )
        if content and "FORBIDDEN_SHA" in content:
            return scar_predicates.PredicateResult(
                scar_id="S007",
                name="block bad marker",
                passed=False,
                reason="[S007] block bad marker FAILED (exit 1): forbidden marker",
                returncode=1,
                elapsed_ms=5,
            )
        return None

    monkeypatch.setattr(scar_predicates, "evaluate", fake_evaluate)

    agent = MindAgent.__new__(MindAgent)
    agent.memory = SimpleNamespace(memory_dir=tmp_path / "memory")
    (tmp_path / "memory").mkdir(parents=True, exist_ok=True)

    # Verify the helper exposed on MindAgent gates both write_file and edit_file
    blocked_write = agent._check_file_scar_predicates(
        "write_file", {"path": str(tmp_path / "doc.md"), "content": "bad FORBIDDEN_SHA"}
    )
    assert blocked_write is not None and "S007" in blocked_write

    blocked_edit = agent._check_file_scar_predicates(
        "edit_file",
        {"path": str(tmp_path / "doc.md"), "old_str": "old", "new_str": "bad FORBIDDEN_SHA"},
    )
    assert blocked_edit is not None and "S007" in blocked_edit

    allowed = agent._check_file_scar_predicates(
        "write_file", {"path": str(tmp_path / "doc.md"), "content": "clean content"}
    )
    assert allowed is None
    assert [c["tool"] for c in seen_calls] == ["write_file", "edit_file", "write_file"]
    assert seen_calls[1]["content"] == "bad FORBIDDEN_SHA"
