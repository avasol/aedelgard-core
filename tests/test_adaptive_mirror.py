"""THE ADAPTIVE MIRROR (v0.14.1) — thinking-dialect self-healing.

Under test: a brain that rejects {"type":"enabled"} with the API's own
"use adaptive" correction gets ONE retry speaking adaptive, and the lesson
is remembered per model; a brain that rejects thinking entirely gets a
retry with thinking dropped; unrelated errors are never swallowed; and a
model switch mid-session consults its own learned dialect, not another's.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ADAPTIVE_ERR = (
    'Aedelgard relay HTTP 502: Anthropic error: Error code: 400 - '
    '{"type": "error", "error": {"type": "invalid_request_error", "message": '
    '"\\"thinking.type.enabled\\" is not supported for this model. '
    'Use \\"thinking.type.adaptive\\" and \\"output_config.effort\\" '
    'to control thinking behavior."}}'
)
UNSUPPORTED_ERR = (
    'Anthropic error: Error code: 400 - thinking is not supported '
    'for this model.'
)


def _agent(tmp_path, mk, mm, create_fn):
    mm.return_value.memory_dir = tmp_path
    mm.return_value.build_system_blocks.return_value = [
        {"type": "text", "text": "soul"}]
    provider = MagicMock()
    provider.complete = create_fn
    mk.return_value = provider
    from harness.agent import GaladrielAgent
    return GaladrielAgent(api_key="test", config_dir=str(tmp_path),
                          memory_dir=str(tmp_path))


def _text_response():
    return SimpleNamespace(stop_reason="end_turn",
                           content=[{"type": "text", "text": "hi"}],
                           usage=None)


def test_enabled_rejection_retries_as_adaptive(tmp_path):
    calls = []
    async def fake(**kwargs):
        calls.append(kwargs.get("thinking"))
        if len(calls) == 1:
            raise RuntimeError(ADAPTIVE_ERR)
        return _text_response()
    with patch("harness.agent.make_provider") as mk, \
         patch("harness.agent.MemoryManager") as mm:
        agent = _agent(tmp_path, mk, mm, fake)
        out = asyncio.run(agent.respond("hello", channel_id="tower"))
    assert out == "hi"
    assert calls[0] == {"type": "enabled",
                        "budget_tokens": agent.thinking_budget,
                        "display": "summarized"}
    assert calls[1] == {"type": "adaptive", "display": "summarized"}
    assert agent._thinking_modes[agent.model] == "adaptive"


def test_dialect_is_remembered_within_session(tmp_path):
    calls = []
    async def fake(**kwargs):
        calls.append(kwargs.get("thinking"))
        if len(calls) == 1:
            raise RuntimeError(ADAPTIVE_ERR)
        return _text_response()
    with patch("harness.agent.make_provider") as mk, \
         patch("harness.agent.MemoryManager") as mm:
        agent = _agent(tmp_path, mk, mm, fake)
        asyncio.run(agent.respond("one", channel_id="tower"))
        asyncio.run(agent.respond("two", channel_id="tower"))
    # turn 2 must speak adaptive on its FIRST call — no re-learning
    assert calls[2] == {"type": "adaptive", "display": "summarized"}
    assert len(calls) == 3


def test_full_rejection_drops_thinking(tmp_path):
    calls = []
    async def fake(**kwargs):
        calls.append(kwargs.get("thinking"))
        if len(calls) == 1:
            raise RuntimeError(UNSUPPORTED_ERR)
        return _text_response()
    with patch("harness.agent.make_provider") as mk, \
         patch("harness.agent.MemoryManager") as mm:
        agent = _agent(tmp_path, mk, mm, fake)
        out = asyncio.run(agent.respond("hello", channel_id="tower"))
    assert out == "hi"
    assert calls[1] is None
    assert agent._thinking_modes[agent.model] is None


def test_unrelated_error_is_not_swallowed(tmp_path):
    async def fake(**kwargs):
        raise RuntimeError("overloaded_error: try again later")
    with patch("harness.agent.make_provider") as mk, \
         patch("harness.agent.MemoryManager") as mm:
        agent = _agent(tmp_path, mk, mm, fake)
        try:
            asyncio.run(agent.respond("hello", channel_id="tower"))
            raised = False
        except Exception:
            raised = True
    assert raised, "non-thinking errors must propagate"


def test_model_switch_consults_own_dialect(tmp_path):
    calls = []
    async def fake(**kwargs):
        calls.append((kwargs.get("model"), kwargs.get("thinking")))
        if kwargs.get("model") == "new-brain" and \
                (kwargs.get("thinking") or {}).get("type") == "enabled":
            raise RuntimeError(ADAPTIVE_ERR)
        return _text_response()
    with patch("harness.agent.make_provider") as mk, \
         patch("harness.agent.MemoryManager") as mm:
        agent = _agent(tmp_path, mk, mm, fake)
        agent.model = "new-brain"
        asyncio.run(agent.respond("one", channel_id="tower"))
        agent.model = "old-brain"   # the mid-flight switch, reversed
        asyncio.run(agent.respond("two", channel_id="tower"))
    assert agent._thinking_modes.get("new-brain") == "adaptive"
    # old-brain never learned anything — it still speaks enabled
    assert calls[-1][1] == {"type": "enabled",
                            "budget_tokens": agent.thinking_budget,
                            "display": "summarized"}
