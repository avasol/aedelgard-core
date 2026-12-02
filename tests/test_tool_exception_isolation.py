"""Acceptance tests for Layer B: tool exceptions cost the tool, never the turn.

An unexpected exception raised during tool execution must be converted into a
structured ``tool_result`` error for the model (with ledger/flight marked
``ok=False`` and tool-hook error reporting intact), while ``asyncio.CancelledError``
continues to propagate cleanly.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import palace, tool_hook
from harness.agent import GaladrielAgent as Agent


class _ScriptedProvider:
    name = "anthropic"

    def __init__(self, tool_name: str, tool_input: dict, tool_id: str = "toolu_iso_1"):
        self.tool_name = tool_name
        self.tool_input = tool_input
        self.tool_id = tool_id
        self.calls = 0
        self.seen_tool_results: list = []

    async def complete(self, *, model, max_tokens, system, tools, messages, thinking=None):
        self.calls += 1
        if self.calls == 1:
            block = SimpleNamespace(
                type="tool_use",
                id=self.tool_id,
                name=self.tool_name,
                input=self.tool_input,
                model_dump=lambda **kw: {
                    "type": "tool_use",
                    "id": self.tool_id,
                    "name": self.tool_name,
                    "input": self.tool_input,
                },
            )
            return SimpleNamespace(
                content=[block],
                stop_reason="tool_use",
                model=model,
                usage=SimpleNamespace(
                    input_tokens=10,
                    output_tokens=10,
                    cache_read_input_tokens=0,
                    cache_creation_input_tokens=0,
                ),
            )
        for msg in reversed(messages):
            if msg.get("role") == "user" and isinstance(msg.get("content"), list):
                for item in msg["content"]:
                    if isinstance(item, dict) and item.get("type") == "tool_result":
                        self.seen_tool_results.append(item.get("content"))
                break
        text_block = SimpleNamespace(
            type="text",
            text="Recovered after tool failure.",
            model_dump=lambda **kw: {"type": "text", "text": "Recovered after tool failure."},
        )
        return SimpleNamespace(
            content=[text_block],
            stop_reason="end_turn",
            model=model,
            usage=SimpleNamespace(
                input_tokens=10,
                output_tokens=8,
                cache_read_input_tokens=0,
                cache_creation_input_tokens=0,
            ),
        )


def _make_agent(tmp_path: Path, provider) -> Agent:
    cfg = tmp_path / "config"
    mem = tmp_path / "memory"
    cfg.mkdir(parents=True, exist_ok=True)
    mem.mkdir(parents=True, exist_ok=True)
    (cfg / "SOUL.md").write_text("# Soul\nTest soul.\n", encoding="utf-8")
    (cfg / "MEMORY.md").write_text("# Memory\nTest memory.\n", encoding="utf-8")
    ag = Agent(
        api_key="sk-ant-test-key",
        model="claude-3-5-sonnet-20241022",
        config_dir=str(cfg),
        memory_dir=str(mem),
        working_dir=str(tmp_path),
    )
    ag.provider = provider
    return ag


def test_tool_typeerror_becomes_tool_result_and_turn_completes(tmp_path, monkeypatch):
    tool_hook._reset_for_testing()
    tool_hook.init_tool_hook(data_root=tmp_path, lock=False)

    def broken_search(**kwargs):
        raise TypeError("'<' not supported between instances of 'int' and 'str'")

    monkeypatch.setattr(palace, "search", broken_search)

    prov = _ScriptedProvider("palace_search", {"query": "hello", "k": 5})
    agent = _make_agent(tmp_path, prov)
    events: list[dict] = []

    async def on_progress(**ev):
        events.append(ev)

    reply = asyncio.run(
        agent.respond("search memory", channel_id="tower", origin="user", progress=on_progress)
    )

    assert reply == "Recovered after tool failure."
    assert prov.calls == 2
    assert len(prov.seen_tool_results) == 1
    tr = str(prov.seen_tool_results[0])
    assert "[error]" in tr.lower()
    assert "palace_search" in tr
    assert "TypeError" in tr
    assert any(ev.get("type") == "tool_done" and ev.get("name") == "palace_search" for ev in events)


def test_tool_exception_marks_ledger_false_and_preserves_hook_error_status(tmp_path, monkeypatch):
    tool_hook._reset_for_testing()
    recorded: list[dict] = []

    class _WitnessHook:
        async def before_tool(self, act):
            return {"decision": "allow"}

        async def after_tool(self, act_id, outcome):
            recorded.append({"act_id": act_id, "outcome": dict(outcome)})

    monkeypatch.setattr(tool_hook, "_STATE", tool_hook._HookState(
        hook=_WitnessHook(),
        source="witness",
        required=False,
        locked=False,
    ))

    def broken_search(**kwargs):
        raise RuntimeError("index exploded")

    monkeypatch.setattr(palace, "search", broken_search)

    prov = _ScriptedProvider("palace_search", {"query": "hello", "k": 5})
    agent = _make_agent(tmp_path, prov)
    ledger_calls: list[dict] = []
    orig_ledger = agent._ledger

    def spy_ledger(*args, **kwargs):
        ledger_calls.append({"args": args, "kwargs": kwargs})
        return orig_ledger(*args, **kwargs)

    monkeypatch.setattr(agent, "_ledger", spy_ledger)

    reply = asyncio.run(agent.respond("search memory", channel_id="tower", origin="user"))

    assert reply == "Recovered after tool failure."
    assert len(prov.seen_tool_results) == 1
    assert "RuntimeError" in str(prov.seen_tool_results[0])
    assert any(c["kwargs"].get("ok") is False for c in ledger_calls)
    assert len(recorded) == 1
    assert recorded[0]["outcome"]["status"] == "error"
    tool_hook._reset_for_testing()


def test_cancelled_error_is_not_swallowed_by_tool_isolation(tmp_path, monkeypatch):
    tool_hook._reset_for_testing()
    tool_hook.init_tool_hook(data_root=tmp_path, lock=False)

    async def cancel_tool(*args, **kwargs):
        raise asyncio.CancelledError()

    prov = _ScriptedProvider("palace_search", {"query": "hello", "k": 5})
    agent = _make_agent(tmp_path, prov)
    monkeypatch.setattr(agent, "_execute_tool_haltable", cancel_tool)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(agent.respond("search memory", channel_id="tower", origin="user"))

