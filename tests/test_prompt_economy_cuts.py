"""Red-first acceptance tests for the 3 prompt-token economy body cuts:

1. Warm-cache hard-cap rollover (harness/rollover.py + harness/agent.py).
2. Completed-turn thinking & thought_signature strip at turn-end
   (harness/thinking_preservation.py + harness/agent.py).
3. Tighter spill defaults & oversized [SYSTEM:DRONE_DONE] wake spilling
   (harness/spill.py + harness/tools.py + harness/scheduler.py).
"""
from __future__ import annotations

import inspect
from pathlib import Path

from harness import rollover, spill, thinking_preservation, tools


# --- Cut 1: Warm-cache hard-cap rollover ------------------------------------


def test_rollover_warm_cache_hard_cap_triggers_above_max_tokens():
    assert hasattr(rollover, "MAX_TOKENS")
    assert rollover.MAX_TOKENS == 150_000
    # Warm thread (idle_s=10 < 300) above MAX_TOKENS rolls over
    assert rollover.should_roll(tokens=160_000, idle_s=10)
    # Unknown idle_s (e.g. post-restart replay) above MAX_TOKENS rolls over
    assert rollover.should_roll(tokens=160_000, idle_s=None)
    # Warm thread below MAX_TOKENS does NOT roll over
    assert not rollover.should_roll(tokens=80_000, idle_s=10)
    # Kill switch (max_tokens=0) disables the warm-cache ceiling
    assert not rollover.should_roll(tokens=200_000, idle_s=10, max_tokens=0)
    # Cold-cache path still works below MAX_TOKENS
    assert rollover.should_roll(tokens=80_000, idle_s=400)


# --- Cut 2: Completed-turn thinking strip at turn-end -----------------------


def test_strip_completed_turn_thinking_strips_only_completed_turn(monkeypatch):
    monkeypatch.delenv("AEDELGARD_STRIP_COMPLETED_THINKING", raising=False)
    assert thinking_preservation.strip_completed_turn_thinking_enabled() is True

    prior_thinking = {"type": "thinking", "thinking": "older reasoning", "signature": "sig_old"}
    prior_tool = {
        "type": "tool_use",
        "id": "call_0",
        "name": "run_shell",
        "input": {"command": "echo hi"},
        "thought_signature": "gem_sig_old",
    }
    curr_thinking = {"type": "thinking", "thinking": "turn reasoning", "signature": "sig_new"}
    curr_redacted = {"type": "redacted_thinking", "data": "opaque_blob"}
    curr_tool = {
        "type": "tool_use",
        "id": "call_1",
        "name": "palace_search",
        "input": {"query": "test"},
        "thought_signature": "gem_sig_new",
    }

    messages = [
        {"role": "user", "content": "turn 1"},
        {"role": "assistant", "content": [prior_thinking, prior_tool]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call_0", "content": "hi"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "done 1"}]},
        # --- start_idx = 4 (turn 2) ---
        {"role": "user", "content": "turn 2"},
        {"role": "assistant", "content": [curr_thinking, curr_redacted, curr_tool]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call_1", "content": "ok"}]},
        {"role": "assistant", "content": [{"type": "thinking", "thinking": "final thought", "signature": "sig_f"}]},
    ]

    removed = thinking_preservation.strip_completed_turn_thinking(messages, start_idx=4)
    # Dropped: curr_thinking, curr_redacted, curr_tool.thought_signature, final thinking = 4
    assert removed == 4

    # Prior turn (index < 4) MUST stay byte-identical so warm prompt cache is untouched
    assert messages[1]["content"][0] == prior_thinking
    assert messages[1]["content"][1]["thought_signature"] == "gem_sig_old"

    # Turn 2 assistant tool message keeps tool_use without thinking blocks or thought_signature
    assert len(messages[5]["content"]) == 1
    assert messages[5]["content"][0]["type"] == "tool_use"
    assert "thought_signature" not in messages[5]["content"][0]

    # Turn 2 thinking-only message gets placeholder text so API never sees empty content
    assert messages[7]["content"] == [{"type": "text", "text": "(reasoning elided)"}]

    # Idempotent
    assert thinking_preservation.strip_completed_turn_thinking(messages, start_idx=4) == 0


def test_strip_completed_turn_thinking_respects_kill_switch(monkeypatch):
    monkeypatch.setenv("AEDELGARD_STRIP_COMPLETED_THINKING", "0")
    assert thinking_preservation.strip_completed_turn_thinking_enabled() is False
    messages = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": [{"type": "thinking", "thinking": "abc", "signature": "s"}, {"type": "text", "text": "ok"}]},
    ]
    assert thinking_preservation.strip_completed_turn_thinking(messages, start_idx=0) == 0
    assert len(messages[1]["content"]) == 2


def test_agent_wires_strip_completed_turn_thinking_and_warm_rollover():
    from harness import agent as agent_mod

    src = inspect.getsource(agent_mod)
    assert "strip_completed_turn_thinking" in src
    # _maybe_rollover should still compute idle_s=None when channel_id not in stamps
    # so warm/unknown-idle oversized threads can hit MAX_TOKENS rollover when the
    # operator sets AEDELGARD_ROLLOVER_MAX_TOKENS (THE MEASURED CEILING: otherwise
    # the per-model ceiling trim bounds a warm thread with a deep cut).
    roll_src = inspect.getsource(agent_mod.MindAgent._maybe_rollover)
    assert "tokens_before, idle_s," in roll_src
    assert "AEDELGARD_ROLLOVER_MAX_TOKENS" in roll_src
    assert "if not isinstance(stamps, dict) or channel_id not in stamps:\n                return None" not in roll_src


# --- Cut 3: Tighter spill defaults & DRONE_DONE wake spilling ---------------


def test_spill_defaults_tightened_without_breaking_head_tail_or_max_read(tmp_path):
    assert spill._DEFAULT_THRESHOLD == 4500
    assert spill._DEFAULT_READ == 4000
    assert spill._HEAD == 2000
    assert spill._TAIL == 1500
    assert spill._MAX_READ == 12000

    # A 5000-char payload now spills under the tightened 4500-char threshold
    text = "A" * 5000
    out = spill.maybe_spill(tmp_path, text, tool="run_shell")
    assert "[SPILL " in out
    assert "length=4000" in out


def test_tools_spill_read_uses_4000_default():
    schema = next(t for t in tools.TOOL_DEFINITIONS if t.get("name") == "spill_read")
    desc = schema["input_schema"]["properties"]["length"]["description"]
    assert "default 4000" in desc
    exec_src = inspect.getsource(tools.execute_tool)
    assert 'inputs.get("length", 4000)' in exec_src


def test_scheduler_drone_done_spills_oversized_worker_output():
    from harness import scheduler as sched_mod

    src = inspect.getsource(sched_mod)
    assert "maybe_spill" in src
    assert 'tool="drone_done"' in src or "tool='drone_done'" in src
