"""THE VOLATILE TAIL (docs/SPEC_volatile_tail.md) — Lean Prompt step 1.

The dynamic text (banner, wake-up, daily logs, clock) leaves `system` and rides
the turn's opening user message, in the API copy only, fixed for the turn.
"""
import asyncio
import copy
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

CC = {"type": "ephemeral"}
DYN = "# Daily Log (today)\n\n- 09:00 a line\n\n---\n\nCurrent date/time: 2026-10-25 09:00:00"


def _cc_count(messages):
    n = 0
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            n += sum(1 for b in c if isinstance(b, dict) and "cache_control" in b)
    return n


def _no_cc(blocks):
    return [{k: v for k, v in b.items() if k != "cache_control"} for b in blocks]


# ── the pure seam ─────────────────────────────────────────────────────────────

def test_header_names_the_body_not_the_user():
    from harness.volatile_tail import TAIL_HEADER
    assert TAIL_HEADER.strip()
    assert "not" in TAIL_HEADER.lower() and "user" in TAIL_HEADER.lower()


def test_enabled_defaults_on_and_zero_turns_it_off(monkeypatch):
    from harness import volatile_tail as vt
    monkeypatch.delenv("AEDELGARD_VOLATILE_TAIL", raising=False)
    assert vt.enabled() is True
    monkeypatch.setenv("AEDELGARD_VOLATILE_TAIL", "0")
    assert vt.enabled() is False
    monkeypatch.setenv("AEDELGARD_VOLATILE_TAIL", "1")
    assert vt.enabled() is True


def test_tail_on_opener_with_pre_tail_and_last_breakpoints():
    from harness.volatile_tail import prepare_messages, TAIL_HEADER
    msgs = [{"role": "user", "content": "hello"}]
    out = prepare_messages(msgs, 0, DYN)
    blocks = out[0]["content"]
    assert blocks[0] == {"type": "text", "text": "hello", "cache_control": CC}
    assert blocks[-1]["type"] == "text"
    assert blocks[-1]["text"] == TAIL_HEADER + DYN
    assert blocks[-1].get("cache_control") == CC   # opener is also the last message
    assert len(blocks) == 2


def test_input_is_never_mutated():
    from harness.volatile_tail import prepare_messages
    msgs = [{"role": "user", "content": "one"},
            {"role": "assistant", "content": [{"type": "text", "text": "reply"}]},
            {"role": "user", "content": [{"type": "text", "text": "two"}]},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "t1",
                                                "name": "x", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1",
                                           "content": "ok"}]}]
    before = copy.deepcopy(msgs)
    prepare_messages(msgs, 2, DYN, anchor_index=0)
    assert msgs == before


def test_cascade_shape_tail_stays_on_opener_last_gets_breakpoint():
    from harness.volatile_tail import prepare_messages, TAIL_HEADER
    msgs = [{"role": "user", "content": [{"type": "text", "text": "do it"}]},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "t1",
                                                "name": "x", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1",
                                           "content": "ok"}]}]
    out = prepare_messages(msgs, 0, DYN)
    opener = out[0]["content"]
    assert opener[0].get("cache_control") == CC               # pre-tail
    assert opener[-1]["text"] == TAIL_HEADER + DYN
    assert "cache_control" not in opener[-1]                    # tail itself: not last
    assert out[2]["content"][-1].get("cache_control") == CC    # last
    assert all("Current date/time" not in json.dumps(m) for m in out[1:])
    assert _cc_count(out) == 2


def test_anchor_on_previous_opener_and_string_normalised():
    from harness.volatile_tail import prepare_messages
    msgs = [{"role": "user", "content": "first"},
            {"role": "assistant", "content": [{"type": "text", "text": "a"}]},
            {"role": "user", "content": "second"}]
    out = prepare_messages(msgs, 2, DYN, anchor_index=0)
    assert out[0]["content"] == [{"type": "text", "text": "first", "cache_control": CC}]
    assert out[2]["content"][0] == {"type": "text", "text": "second", "cache_control": CC}
    assert _cc_count(out) == 3
    assert "cache_control" not in out[1]["content"][0]


def test_anchor_ignored_unless_before_opener():
    from harness.volatile_tail import prepare_messages
    msgs = [{"role": "user", "content": "first"},
            {"role": "assistant", "content": [{"type": "text", "text": "a"}]},
            {"role": "user", "content": "second"}]
    for bad in (2, 5, -1):
        out = prepare_messages(msgs, 2, DYN, anchor_index=bad)
        assert "cache_control" not in json.dumps(out[0])


def test_missing_opener_falls_back_to_last_message():
    from harness.volatile_tail import prepare_messages, TAIL_HEADER
    msgs = [{"role": "user", "content": "x"},
            {"role": "assistant", "content": [{"type": "text", "text": "a"}]},
            {"role": "user", "content": "y"}]
    for opener in (None, 9):
        out = prepare_messages(msgs, opener, DYN)
        assert out[-1]["content"][-1]["text"] == TAIL_HEADER + DYN
        assert out[0]["content"] == "x" or "Current date/time" not in json.dumps(out[0])


def test_image_opener_keeps_its_blocks_and_tail_goes_after():
    from harness.volatile_tail import prepare_messages, TAIL_HEADER
    img = {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                       "data": "AAAA"}}
    msgs = [{"role": "user", "content": [{"type": "text", "text": "look"}, img]}]
    out = prepare_messages(msgs, 0, DYN)
    blocks = out[0]["content"]
    assert blocks[0] == {"type": "text", "text": "look"}
    assert blocks[1] == {**img, "cache_control": CC}
    assert blocks[2]["text"] == TAIL_HEADER + DYN


def test_strip_tool_breakpoints():
    from harness.volatile_tail import strip_tool_breakpoints
    tools = [{"name": "a"}, {"name": "b", "cache_control": CC}]
    out = strip_tool_breakpoints(tools)
    assert out == [{"name": "a"}, {"name": "b"}]
    assert tools[1]["cache_control"] == CC                      # input untouched


# ── MemoryManager ─────────────────────────────────────────────────────────────

def test_memory_volatile_tail_returns_only_the_stable_block(tmp_path):
    from harness.memory import MemoryManager
    (tmp_path / "config").mkdir()
    mm = MemoryManager(config_dir=str(tmp_path / "config"),
                       memory_dir=str(tmp_path / "memory"))
    full = mm.build_system_blocks()
    lean = mm.build_system_blocks(volatile_tail=True)
    assert len(lean) == 1
    assert lean[0] == full[0]
    assert "Current date/time" not in lean[0]["text"]


# ── agent wiring ──────────────────────────────────────────────────────────────

def _agent(tmp_path, mk, mm, responses):
    mm.return_value.memory_dir = tmp_path
    mm.return_value.config_dir = tmp_path

    def _blocks(volatile_tail=False):
        b = [{"type": "text", "text": "soul", "cache_control": CC}]
        return b if volatile_tail else b + [{"type": "text", "text": DYN}]
    mm.return_value.build_system_blocks.side_effect = _blocks
    mm.return_value.build_dynamic_text.return_value = DYN
    calls = []
    it = iter(responses)

    async def fake(**kwargs):
        calls.append(copy.deepcopy({k: kwargs.get(k) for k in
                                    ("system", "messages", "tools")}))
        return next(it)
    provider = MagicMock()
    provider.complete = fake
    mk.return_value = provider
    from harness.agent import GaladrielAgent
    agent = GaladrielAgent(api_key="test", config_dir=str(tmp_path),
                           memory_dir=str(tmp_path))
    return agent, calls


def _end(text="hi"):
    return SimpleNamespace(stop_reason="end_turn",
                           content=[SimpleNamespace(type="text", text=text)], usage=None)


def _tool():
    return SimpleNamespace(stop_reason="tool_use", usage=None,
                           content=[SimpleNamespace(type="tool_use", name="run_shell",
                                                    input={"command": "echo hi"}, id="tu_1")])


def _run(tmp_path, responses, turns, env=None, monkeypatch=None):
    if env is not None:
        monkeypatch.setenv("AEDELGARD_VOLATILE_TAIL", env)
    with patch("harness.agent.make_provider") as mk, \
         patch("harness.agent.MemoryManager") as mm, \
         patch("harness.agent.execute_tool") as ex:
        async def fake_exec(*a, **k):
            return "hi\n"
        ex.side_effect = fake_exec
        agent, calls = _agent(tmp_path, mk, mm, responses)
        for t in turns:
            asyncio.run(agent.respond(t, channel_id="tower"))
        return agent, calls, mm.return_value


def test_on_system_is_stable_only_and_tools_carry_no_breakpoint(tmp_path, monkeypatch):
    from harness.volatile_tail import TAIL_HEADER
    agent, calls, mem = _run(tmp_path, [_end()], ["hello"], env="1",
                             monkeypatch=monkeypatch)
    sysj = json.dumps(calls[0]["system"])
    assert "Current date/time" not in sysj
    assert calls[0]["system"][0]["text"] == "soul"
    assert all("cache_control" not in t for t in calls[0]["tools"] or [])
    opener = calls[0]["messages"][0]["content"]
    assert opener[-1]["text"] == TAIL_HEADER + DYN


def test_on_tail_never_stored_or_journalled(tmp_path, monkeypatch):
    agent, calls, mem = _run(tmp_path, [_end()], ["hello"], env="1",
                             monkeypatch=monkeypatch)
    assert "Current date/time" not in json.dumps(agent.conversations["tower"], default=str)
    journal = "".join(p.read_text(encoding="utf-8")
                      for p in tmp_path.rglob("*.jsonl")
                      if "journal" in str(p))
    assert "Current date/time" not in journal


def test_on_cascade_tail_identical_and_built_once(tmp_path, monkeypatch):
    from harness.volatile_tail import TAIL_HEADER
    agent, calls, mem = _run(tmp_path, [_tool(), _end()], ["do the thing"], env="1",
                             monkeypatch=monkeypatch)
    assert len(calls) == 2
    a, b = calls[0]["messages"], calls[1]["messages"]
    assert a[0]["content"][-1]["text"] == TAIL_HEADER + DYN
    assert _no_cc(a[0]["content"]) == _no_cc(b[0]["content"])   # same opener bytes
    assert b[-1]["content"][-1].get("cache_control") == CC
    assert "Current date/time" not in json.dumps(b[1:], default=str)
    assert mem.build_dynamic_text.call_count == 1


def test_on_next_turn_previous_opener_plain_and_anchored(tmp_path, monkeypatch):
    from harness.volatile_tail import TAIL_HEADER
    agent, calls, mem = _run(tmp_path, [_end("one"), _end("two")], ["first", "second"],
                             env="1", monkeypatch=monkeypatch)
    t1, t2 = calls[0]["messages"], calls[1]["messages"]
    prev = t2[0]["content"]
    # the previous opener: its real content only, byte-equal to what turn 1 sent
    # before the tail, and carrying the anchor breakpoint
    assert _no_cc(prev) == _no_cc(t1[0]["content"][:-1])
    assert prev[-1].get("cache_control") == CC
    assert "Current date/time" not in json.dumps(prev, default=str)
    assert t2[-1]["content"][-1]["text"] == TAIL_HEADER + DYN
    assert _cc_count(t2) <= 3
    assert mem.build_dynamic_text.call_count == 2


def test_off_is_byte_identical_to_the_old_layout(tmp_path, monkeypatch):
    from harness.agent import _attach_trailing_cache_control
    agent, calls, mem = _run(tmp_path, [_end()], ["hello"], env="0",
                             monkeypatch=monkeypatch)
    sent = calls[0]
    assert sent["system"] == [{"type": "text", "text": "soul", "cache_control": CC},
                              {"type": "text", "text": DYN}]
    stored = [m for m in agent.conversations["tower"] if m["role"] == "user"][:1]
    assert sent["messages"] == _attach_trailing_cache_control(stored)
    tools = sent["tools"] or []
    if tools:
        assert tools[-1].get("cache_control") == CC
    assert mem.build_dynamic_text.call_count == 0
