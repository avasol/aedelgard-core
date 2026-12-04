"""Regression tests for adaptive thinking dialect negotiation on fallback rungs
and level preservation in tier_routing.thinking_param_for_level.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from harness import tier_routing
from harness.providers import AnthropicProvider, FallbackProvider


# ── tier_routing.thinking_param_for_level ────────────────────────────────────


def test_thinking_param_for_level_preserves_adaptive_default():
    """When default_thinking is adaptive, applying a level must NOT overwrite
    type back to 'enabled'."""
    out = tier_routing.thinking_param_for_level(
        "medium",
        max_tokens=8192,
        default_thinking={"type": "adaptive"},
    )
    assert isinstance(out, dict)
    assert out["type"] == "adaptive"
    assert out["level"] == "medium"
    assert "budget_tokens" not in out


def test_thinking_param_for_level_preserves_adaptive_display():
    out = tier_routing.thinking_param_for_level(
        "low",
        max_tokens=8192,
        default_thinking={"type": "adaptive", "display": "summarized"},
    )
    assert out == {"type": "adaptive", "level": "low", "display": "summarized"}


def test_thinking_param_for_level_enabled_still_default_when_no_adaptive():
    out = tier_routing.thinking_param_for_level("low", max_tokens=8192, default_thinking=None)
    assert out == {"type": "enabled", "budget_tokens": 1024, "level": "low"}


# ── AnthropicProvider adaptive negotiation on HTTP 400 ───────────────────────


class _FakeAdaptiveMessages:
    """Simulates an Anthropic model that rejects thinking.type='enabled' and
    requires thinking.type='adaptive' (+ optional output_config.effort)."""

    def __init__(self):
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        thinking = kwargs.get("thinking")
        if isinstance(thinking, dict) and thinking.get("type") == "enabled":
            raise Exception(
                'Error code: 400 - {"type":"error","error":{"type":"invalid_request_error",'
                '"message":"thinking.type.enabled is not supported for this model. '
                'Use thinking.type.adaptive and output_config.effort."}}'
            )
        return SimpleNamespace(id="msg_ok", content=[], usage=None)

    def stream(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(kwargs=kwargs)


class _TimeoutPrimary:
    name = "gemini"

    def __init__(self):
        self.calls = 0

    async def complete(self, **kwargs):
        self.calls += 1
        raise TimeoutError("ReadTimeout")


def _make_fake_anthropic_provider():
    p = AnthropicProvider.__new__(AnthropicProvider)
    p.name = "anthropic"
    p._key_defect = None
    fake_msgs = _FakeAdaptiveMessages()
    p.client = SimpleNamespace(messages=fake_msgs)
    return p, fake_msgs


def test_anthropic_provider_negotiates_adaptive_and_retries_once_without_rerunning_primary():
    """When FallbackProvider steps down from a timed-out primary to an Anthropic
    rung that rejects thinking.type.enabled, AnthropicProvider translates to
    thinking={'type':'adaptive'} + output_config={'effort':...} and succeeds
    immediately without re-running Rung 0."""
    async def _run():
        primary = _TimeoutPrimary()
        anth, fake_msgs = _make_fake_anthropic_provider()
        ladder = FallbackProvider([(primary, "primary-model"), (anth, "claude-adaptive-model")])

        raw = await ladder.complete(
            model="primary-model",
            max_tokens=4096,
            system=[{"type": "text", "text": "sys"}],
            tools=[],
            messages=[{"role": "user", "content": "hello"}],
            thinking={"type": "enabled", "budget_tokens": 4096, "level": "medium"},
        )
        assert raw.id == "msg_ok"
        # Primary was only tried ONCE (no second 20-minute timeout!)
        assert primary.calls == 1
        # Anthropic saw the initial 400 and immediately retried with adaptive + effort
        assert len(fake_msgs.calls) == 2
        retry_call = fake_msgs.calls[1]
        assert retry_call["thinking"] == {"type": "adaptive"}
        assert retry_call.get("output_config") == {"effort": "medium"}

        # Subsequent call on the same model uses adaptive proactively (only 1 call)
        raw2 = await anth.complete(
            model="claude-adaptive-model",
            max_tokens=4096,
            system=[{"type": "text", "text": "sys"}],
            tools=[],
            messages=[{"role": "user", "content": "second"}],
            thinking={"type": "enabled", "budget_tokens": 4096, "level": "high"},
        )
        assert raw2.id == "msg_ok"
        assert len(fake_msgs.calls) == 3
        assert fake_msgs.calls[2]["thinking"] == {"type": "adaptive"}
        assert fake_msgs.calls[2].get("output_config") == {"effort": "high"}

    asyncio.run(_run())


def test_anthropic_stream_complete_maps_adaptive_level_to_output_config():
    anth, fake_msgs = _make_fake_anthropic_provider()
    anth.stream_complete(
        model="claude-adaptive-model",
        max_tokens=4096,
        system=[{"type": "text", "text": "sys"}],
        tools=[],
        messages=[{"role": "user", "content": "hi"}],
        thinking={"type": "adaptive", "level": "low"},
    )
    assert len(fake_msgs.calls) == 1
    assert fake_msgs.calls[0]["thinking"] == {"type": "adaptive"}
    assert fake_msgs.calls[0].get("output_config") == {"effort": "low"}
