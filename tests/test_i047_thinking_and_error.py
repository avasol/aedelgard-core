"""Acceptance tests for I-047:
1. Preserved-thinking recovery across multi-step tool cascades (`thinking_mismatch_retries`
   resets on each successful provider call, and `is_prefix_mismatch_error` recognizes
   `Invalid 'signature' in 'thinking' block` / `bound to a different conversation`).
2. `_extract_api_message` in `harness/error_humanizer.py` does not chop 400 messages at 300 chars
   mid-word / mid-backtick.
3. `tower/templates/chat.html` error rendering does not produce duplicate `⚠ ⚠️` prefixes or
   raw unrendered backticks.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class _MockBlock:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)

    def model_dump(self, exclude_none=True):
        return dict(self.__dict__)


def test_is_prefix_mismatch_error_recognizes_invalid_signature_and_bound_conversation():
    from harness.thinking_preservation import is_prefix_mismatch_error

    err = Exception(
        "messages.59.content.0: Invalid `signature` in `thinking` block. "
        "The block is bound to a different conversation."
    )
    assert is_prefix_mismatch_error(err) is True

    err_sig_only = Exception("messages.12.content.0: Invalid `signature` in `thinking` block")
    assert is_prefix_mismatch_error(err_sig_only) is True


def test_thinking_mismatch_retries_resets_across_cascade_steps(tmp_path, monkeypatch):
    """If Call 1 in a turn hits a preserved-thinking 400, strips thinking blocks,
    and succeeds with a tool_use (e.g. memory_log), then Call 2 after the tool
    execution hits ANOTHER preserved-thinking 400 on the newly added thinking block,
    the agent must strip and recover on Call 2 as well instead of crashing the turn."""
    import harness.agent as agent_mod
    from harness.agent import GaladrielAgent

    monkeypatch.setenv("AGENT_PRESERVED_THINKING_RECOVERY", "drop_block")

    calls = []

    class _Provider:
        name = "anthropic"

        async def complete(self, **kwargs):
            idx = len(calls)
            calls.append(kwargs["messages"])
            if idx == 0:
                # Call 1 attempt 1: fails on old thinking block
                raise RuntimeError(
                    "400 invalid_request_error: messages.1.content.0: Invalid `signature` "
                    "in `thinking` block. The block is bound to a different conversation."
                )
            if idx == 1:
                # Call 1 attempt 2 (after stripping): succeeds with a new thinking block + tool_use
                return SimpleNamespace(
                    stop_reason="tool_use",
                    content=[
                        _MockBlock(
                            type="thinking",
                            thinking="step 1 thought",
                            signature="sig_step1",
                        ),
                        _MockBlock(
                            type="tool_use",
                            id="tu_1",
                            name="memory_log",
                            input={"entry": "logged fact"},
                        ),
                    ],
                    usage=SimpleNamespace(
                        input_tokens=10,
                        output_tokens=10,
                        cache_read_input_tokens=0,
                        cache_creation_input_tokens=0,
                    ),
                )
            if idx == 2:
                # Call 2 attempt 1 (after tool execution): fails on step 1's thinking block!
                raise RuntimeError(
                    "400 invalid_request_error: messages.3.content.0: Invalid `signature` "
                    "in `thinking` block. The block is bound to a different conversation."
                )
            # Call 2 attempt 2 (after stripping step 1's thinking block): succeeds with final text
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[_MockBlock(type="text", text="Cascade recovered cleanly.")],
                usage=SimpleNamespace(
                    input_tokens=10,
                    output_tokens=10,
                    cache_read_input_tokens=0,
                    cache_creation_input_tokens=0,
                ),
            )

    monkeypatch.setattr(agent_mod, "make_provider", lambda **_kw: _Provider())

    async def _fake_execute_tool(name, tool_input, **_kw):
        return "logged ok"

    monkeypatch.setattr(agent_mod, "execute_tool", _fake_execute_tool)

    cfg_dir = tmp_path / "config"
    mem_dir = tmp_path / "memory"
    dbg_dir = tmp_path / "debug"
    cfg_dir.mkdir()
    mem_dir.mkdir()
    dbg_dir.mkdir()

    agent = GaladrielAgent(
        api_key="sk-ant-test",
        model="claude-fable-5-2",
        config_dir=str(cfg_dir),
        memory_dir=str(mem_dir),
        working_dir=str(tmp_path),
        debug_dir=str(dbg_dir),
    )

    # Seed conversation with an old assistant turn holding a thinking block
    agent.conversations["ch1"] = [
        {"role": "user", "content": "earlier turn"},
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "old thought", "signature": "sig_old"},
                {"type": "text", "text": "earlier answer"},
            ],
        },
    ]

    reply = asyncio.run(agent.respond("run cascade", channel_id="ch1"))
    assert reply == "Cascade recovered cleanly."
    assert len(calls) == 4


def test_error_humanizer_does_not_truncate_at_300_chars_or_leave_unclosed_backtick():
    import anthropic
    import httpx
    from harness.error_humanizer import humanize_anthropic_error

    long_msg = (
        "messages.59.content.0: Invalid `signature` in `thinking` block. "
        "The block is bound to a different conversation, and "
        "`thinking.block_binding.prefix_mismatch_behavior` is set to `'error'`. "
        "To drop invalid blocks instead, set "
        "`thinking.block_binding.prefix_mismatch_behavior` to `'drop_block'` "
        "(requires the `'thinking-binding-controls-2026-08-01'` value in the "
        "`'anthropic-beta'` header)."
    )
    assert len(long_msg) > 350

    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    resp = httpx.Response(400, request=req)
    exc = anthropic.BadRequestError(
        message=long_msg,
        response=resp,
        body={"type": "error", "error": {"type": "invalid_request_error", "message": long_msg}},
    )

    rendered = humanize_anthropic_error(exc)
    assert rendered is not None
    # Full message preserved (not chopped at 'anthropic-beta' h)
    assert "`'anthropic-beta'` header" in rendered
    assert "thinking-binding-controls-2026-08-01" in rendered
    # Even number of backticks so markdown code spans are balanced
    assert rendered.count("`") % 2 == 0


def test_chat_html_error_rendering_no_double_warning_and_formats_code():
    chat_html = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    # Must define or use a helper that strips leading warning icons so error_humanizer's
    # leading ⚠️ is never doubled into "⚠ ⚠️", and renders markdown/code backticks cleanly.
    assert "formatErrorHtml" in chat_html
    assert "finalEl.innerHTML=formatErrorHtml(" in chat_html
