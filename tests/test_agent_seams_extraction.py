"""Acceptance tests for the 5 extracted seams from harness/agent.py (S1-S5).

Each seam lives in its own focused module under harness/ while harness/agent.py
re-exports / delegates to preserve all existing imports and monkeypatch hooks:
  S1: harness/turn_advisories.py  (lines 549-750)
  S2: harness/prompt_assembly.py  (lines 752-931)
  S3: harness/history_archive.py  (lines 1748-1891)
  S4: harness/turn_warnings.py    (lines 1902-1992)
  S5: harness/journal_replay.py   (lines 1532-1599)
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace


def test_s1_turn_advisories():
    from harness import turn_advisories as ta

    assert ta._estimate_msg_tokens({"role": "user", "content": "hello world"}) >= 1
    receipt = ta._build_trim_receipt("tag-1", Path("/tmp/batch"), 3)
    assert receipt["tag"] == "tag-1" and receipt["count"] == 3
    adv = ta._render_recovery_advisory(receipt)
    assert "tag-1" in adv
    assert "max_tokens" in ta._render_max_tokens_advisory(4096, "run_shell").lower() or "4096" in ta._render_max_tokens_advisory(4096, "run_shell")
    assert ta._truncated_tool_name([{"type": "tool_use", "name": "write_file"}]) == "write_file"
    assert ta._render_honest_stop("max_tokens", "write_file")
    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "user", "content": ta._render_max_tokens_advisory(4096, "write_file")},
    ]
    assert ta._strip_output_limit_nudges(msgs) >= 1
    assert ta._resolve_max_tokens_ceiling("claude-opus-5-5") > 0
    assert ta._resolve_history_token_budget(200_000, "claude-opus-5-5") > 0
    warn = ta._format_context_warning(92, "warn", 184_000, 200_000)
    assert "92%" in warn


def test_s2_prompt_assembly():
    from harness import prompt_assembly as pa

    assert pa._serialize_content("plain") == "plain"
    assert isinstance(pa._IMAGE_LIVE_WINDOW, int) and pa._IMAGE_LIVE_WINDOW >= 1
    assert pa._is_human_message({"role": "user", "content": "hello"}) is True
    assert pa._is_human_message({"role": "assistant", "content": "hi"}) is False
    msgs = [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": "second"},
    ]
    assert pa._current_turn_start(msgs) == 2
    aged = pa._age_out_stale_images(msgs, keep_recent=pa._IMAGE_LIVE_WINDOW)
    assert aged == 0
    cached = pa._attach_trailing_cache_control(msgs)
    assert cached[-1]["content"][0]["cache_control"] == {"type": "ephemeral"}
    tools = pa._build_cached_tools()
    assert isinstance(tools, list) and len(tools) > 0
    assert tools[-1].get("cache_control") == {"type": "ephemeral"}


def test_s3_history_archive():
    from harness import history_archive as ha

    for name in (
        "prepare_fallback_history",
        "record_fallback_capacity",
        "stage_fallback_archive",
        "flush_fallback_archive",
        "on_fallback_success",
        "archive_trim_slice",
        "archive_dropped_slice",
    ):
        assert callable(getattr(ha, name, None)), f"missing {name} in harness.history_archive"

    # Smoke-test stage + flush on a minimal stub agent
    archived = []
    stub = SimpleNamespace(
        _pending_fallback_archive={},
        _archive_dropped_slice=lambda ch, dropped: archived.append((ch, list(dropped))),
    )
    ha.stage_fallback_archive(stub, [{"role": "user", "content": "old"}], "tower")
    assert len(stub._pending_fallback_archive.get("tower", [])) == 1
    ha.flush_fallback_archive(stub, "tower")
    assert len(archived) == 1 and archived[0][0] == "tower"
    assert "tower" not in stub._pending_fallback_archive


def test_s4_turn_warnings():
    from harness import turn_warnings as tw

    assert callable(getattr(tw, "maybe_warn_context", None))
    assert callable(getattr(tw, "maybe_warn_output_ceiling", None))

    fired = []

    async def _cb(ch, msg):
        fired.append((ch, msg))

    stub = SimpleNamespace(
        context_warning_callback=_cb,
        context_window=100_000,
        _last_warn_tier={},
        _output_ceiling_streak={},
        max_tokens=4096,
    )
    resp = SimpleNamespace(
        usage=SimpleNamespace(
            input_tokens=92_000,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
            output_tokens=4096,
        ),
        stop_reason="max_tokens",
    )
    asyncio.run(tw.maybe_warn_context(stub, resp, "tower"))
    assert len(fired) == 1 and fired[0][0] == "tower" and "92%" in fired[0][1]

    # Second call at same tier does not re-fire
    asyncio.run(tw.maybe_warn_context(stub, resp, "tower"))
    assert len(fired) == 1


def test_s5_journal_replay(tmp_path):
    from harness import journal_replay as jr

    assert callable(getattr(jr, "replay_journal", None))

    rows_by_day = {}

    class _FakeJournal:
        def read_day(self, day):
            return rows_by_day.get(day, [])

    import datetime as _dt
    today = _dt.datetime.now(_dt.timezone.utc).date().isoformat()
    rows_by_day[today] = [
        {"role": "user", "channel": "tower", "content": "hello", "meta": {"turn": "t1"}},
        {"role": "assistant", "channel": "tower", "content": "world", "meta": {"turn": "t1"}},
        {"role": "user", "channel": "tower", "content": "bad", "meta": {"turn": "t2"}},
        {"role": "event", "channel": "tower", "content": "[turn rolled back]", "meta": {"turn": "t2"}},
    ]

    convs = {}
    stub = SimpleNamespace(
        journal=_FakeJournal(),
        conversations=convs,
        memory=SimpleNamespace(memory_dir=tmp_path),
        _get_messages=lambda ch: convs.setdefault(ch, []),
    )
    jr.replay_journal(stub)
    assert len(convs["tower"]) == 2
    assert [m["content"] for m in convs["tower"]] == ["hello", "world"]


def test_agent_reexports_s1_s2():
    """Wave 2: harness.agent re-exports S1 & S2 symbols by identity."""
    from harness import agent, turn_advisories as ta, prompt_assembly as pa

    for name in (
        "_estimate_msg_tokens",
        "_build_trim_receipt",
        "_render_recovery_advisory",
        "_render_max_tokens_advisory",
        "_truncated_tool_name",
        "_render_honest_stop",
        "_strip_output_limit_nudges",
        "_resolve_max_tokens_ceiling",
        "_resolve_history_token_budget",
        "_format_context_warning",
    ):
        assert getattr(agent, name) is getattr(ta, name), f"agent.{name} must re-export turn_advisories.{name}"

    for name in (
        "_serialize_content",
        "_build_cached_tools",
        "_IMAGE_LIVE_WINDOW",
        "_IMAGE_BLOCK_TYPES",
        "_image_age_placeholder",
        "_is_human_message",
        "_current_turn_start",
        "_age_out_stale_images",
        "_attach_trailing_cache_control",
    ):
        assert getattr(agent, name) is getattr(pa, name), f"agent.{name} must re-export prompt_assembly.{name}"


def test_agent_delegates_s3_s4_s5():
    """Wave 2: MindAgent S3/S4/S5 methods are thin delegators to the extracted seams."""
    import inspect
    from harness.agent import MindAgent

    expected = {
        "_prepare_fallback_history": "history_archive",
        "_record_fallback_capacity": "history_archive",
        "_stage_fallback_archive": "history_archive",
        "_flush_fallback_archive": "history_archive",
        "_on_fallback_success": "history_archive",
        "_archive_trim_slice": "history_archive",
        "_archive_dropped_slice": "history_archive",
        "_maybe_warn_context": "turn_warnings",
        "_maybe_warn_output_ceiling": "turn_warnings",
        "_replay_journal": "journal_replay",
    }
    for method_name, mod_hint in expected.items():
        fn = getattr(MindAgent, method_name)
        src = inspect.getsource(fn)
        assert mod_hint in src, f"MindAgent.{method_name} must delegate to {mod_hint}"
        assert len(src.splitlines()) <= 12, f"MindAgent.{method_name} should be a thin delegator, got {len(src.splitlines())} lines"


def test_agent_line_count_and_ratchet_dropped():
    """Wave 2: harness/agent.py shrinks <= 2950 lines and code_health ceiling ratchets down."""
    from harness import code_health

    root = Path(__file__).resolve().parent.parent
    agent_lines = len((root / "harness" / "agent.py").read_text(encoding="utf-8").splitlines())
    assert agent_lines <= 2950, f"harness/agent.py still {agent_lines} lines (expected <= 2950)"
    ceiling = code_health.FILE_LINE_CEILINGS["harness/agent.py"]
    assert ceiling <= 2950, f"FILE_LINE_CEILINGS['harness/agent.py'] still {ceiling} (expected <= 2950)"
    assert agent_lines <= ceiling, f"harness/agent.py ({agent_lines}) exceeds its own ceiling ({ceiling})"
    report = code_health.check_tree(root)
    assert report["ok"], f"code_health violations: {report['violations']}"
