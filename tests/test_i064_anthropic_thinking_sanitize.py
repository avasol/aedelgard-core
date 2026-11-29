"""I-064 acceptance tests: sanitize Anthropic thinking dict on failover.

When a primary Gemini provider fails over to AnthropicProvider or the
Anthropic-relay AedelgardProvider, tier_routing's hybrid thinking dict
carries Gemini's ``level`` key. Anthropic rejects unknown fields under
``thinking`` with HTTP 400 (non-fallback-worthy).

These tests pin ``sanitize_anthropic_thinking`` in ``harness.provider_routing``
and its wiring in ``AnthropicProvider.complete``,
``AnthropicProvider.stream_complete``, ``AedelgardProvider.complete``, and
``FallbackProvider`` failover.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from harness.provider_routing import sanitize_anthropic_thinking
from harness.providers import (
    AedelgardProvider,
    AnthropicProvider,
    FallbackProvider,
)


# ── Pure helper: sanitize_anthropic_thinking ─────────────────────────────────


@pytest.mark.parametrize("raw", [None, {}, {"level": "high"}, {"effort": "low", "thinkingLevel": "HIGH"}])
def test_sanitize_empty_or_foreign_only_returns_none(raw):
    assert sanitize_anthropic_thinking(raw) is None


@pytest.mark.parametrize(
    "legal",
    [
        {"type": "enabled", "budget_tokens": 8000},
        {"type": "enabled", "budget_tokens": 8000, "display": "summarized"},
        {"type": "adaptive"},
        {"type": "adaptive", "display": "summarized"},
        {"type": "disabled"},
    ],
)
def test_sanitize_preserves_legal_anthropic_dicts(legal):
    assert sanitize_anthropic_thinking(legal) == legal


def test_sanitize_strips_level_without_mutating_caller_dict():
    hybrid = {"type": "enabled", "budget_tokens": 4096, "level": "medium"}
    cleaned = sanitize_anthropic_thinking(hybrid)
    assert cleaned == {"type": "enabled", "budget_tokens": 4096}
    assert hybrid == {"type": "enabled", "budget_tokens": 4096, "level": "medium"}


def test_sanitize_strips_all_foreign_dialect_keys():
    hybrid = {
        "type": "enabled",
        "budget_tokens": 16000,
        "display": "summarized",
        "level": "high",
        "thinkingLevel": "HIGH",
        "thinking_level": "high",
        "thinkingBudget": 16000,
        "budgetTokens": 16000,
        "effort": "high",
        "reasoning_effort": "high",
        "include_thoughts": True,
    }
    assert sanitize_anthropic_thinking(hybrid) == {
        "type": "enabled",
        "budget_tokens": 16000,
        "display": "summarized",
    }


# ── AnthropicProvider.complete & stream_complete ─────────────────────────────


def _make_anthropic_provider():
    p = AnthropicProvider.__new__(AnthropicProvider)
    p._key_defect = None
    p.client = MagicMock()
    p.client.messages = MagicMock()
    p.client.messages.create = AsyncMock(return_value=SimpleNamespace(content=[], stop_reason="end_turn"))
    p.client.messages.stream = MagicMock(return_value="stream-ctx")
    return p


def test_anthropic_complete_strips_level_and_preserves_caller_dict():
    p = _make_anthropic_provider()
    hybrid = {"type": "enabled", "budget_tokens": 4096, "level": "medium"}
    asyncio.run(
        p.complete(
            model="claude-sonnet-4-5",
            max_tokens=1024,
            system="sys",
            tools=[],
            messages=[{"role": "user", "content": "hi"}],
            thinking=hybrid,
        )
    )
    kwargs = p.client.messages.create.call_args.kwargs
    assert kwargs["thinking"] == {"type": "enabled", "budget_tokens": 4096}
    assert "level" in hybrid  # caller's dict untouched


def test_anthropic_complete_omits_thinking_when_only_foreign_keys():
    p = _make_anthropic_provider()
    asyncio.run(
        p.complete(
            model="claude-sonnet-4-5",
            max_tokens=1024,
            system="sys",
            tools=[],
            messages=[{"role": "user", "content": "hi"}],
            thinking={"level": "high"},
        )
    )
    kwargs = p.client.messages.create.call_args.kwargs
    assert "thinking" not in kwargs


def test_anthropic_stream_complete_strips_level():
    p = _make_anthropic_provider()
    hybrid = {"type": "enabled", "budget_tokens": 4096, "level": "low", "display": "summarized"}
    res = p.stream_complete(
        model="claude-sonnet-4-5",
        max_tokens=1024,
        system="sys",
        tools=[],
        messages=[{"role": "user", "content": "hi"}],
        thinking=hybrid,
    )
    assert res == "stream-ctx"
    kwargs = p.client.messages.stream.call_args.kwargs
    assert kwargs["thinking"] == {
        "type": "enabled",
        "budget_tokens": 4096,
        "display": "summarized",
    }


def test_anthropic_stream_complete_omits_thinking_when_only_foreign_keys():
    p = _make_anthropic_provider()
    p.stream_complete(
        model="claude-sonnet-4-5",
        max_tokens=1024,
        system="sys",
        tools=[],
        messages=[{"role": "user", "content": "hi"}],
        thinking={"level": "high"},
    )
    kwargs = p.client.messages.stream.call_args.kwargs
    assert "thinking" not in kwargs


# ── AedelgardProvider.complete (Anthropic relay) ─────────────────────────────


def test_aedelgard_relay_strips_level_from_payload():
    posted = {}

    class _FakeResp:
        status_code = 200
        def json(self):
            return {"content": [], "stop_reason": "end_turn", "usage": {}}
        def raise_for_status(self):
            pass

    class _FakeClient:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, url, json=None, headers=None):
            posted["url"] = url
            posted["json"] = json
            return _FakeResp()

    p = AedelgardProvider.__new__(AedelgardProvider)
    p.broker_url = "https://relay.example.invalid"
    p.device_token = "tok"
    p.device_fingerprint = ""
    p._httpx = SimpleNamespace(AsyncClient=lambda **kw: _FakeClient())

    asyncio.run(
        p.complete(
            model="claude-sonnet-4-5",
            max_tokens=1024,
            system="sys",
            tools=[],
            messages=[{"role": "user", "content": "hi"}],
            thinking={"type": "enabled", "budget_tokens": 4096, "level": "medium"},
        )
    )
    assert posted["json"]["thinking"] == {"type": "enabled", "budget_tokens": 4096}


def test_aedelgard_relay_omits_thinking_when_only_foreign_keys():
    posted = {}

    class _FakeResp:
        status_code = 200
        def json(self):
            return {"content": [], "stop_reason": "end_turn", "usage": {}}
        def raise_for_status(self):
            pass

    class _FakeClient:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, url, json=None, headers=None):
            posted["json"] = json
            return _FakeResp()

    p = AedelgardProvider.__new__(AedelgardProvider)
    p.broker_url = "https://relay.example.invalid"
    p.device_token = "tok"
    p.device_fingerprint = ""
    p._httpx = SimpleNamespace(AsyncClient=lambda **kw: _FakeClient())

    asyncio.run(
        p.complete(
            model="claude-sonnet-4-5",
            max_tokens=1024,
            system="sys",
            tools=[],
            messages=[{"role": "user", "content": "hi"}],
            thinking={"level": "high"},
        )
    )
    assert "thinking" not in posted["json"]


# ── End-to-end FallbackProvider: Gemini 503 -> Anthropic failover ────────────


def test_fallback_gemini_503_to_anthropic_strips_thinking_level():
    class _Transient503(Exception):
        status_code = 503

    primary = MagicMock()
    primary.name = "gemini"
    primary.complete = AsyncMock(side_effect=_Transient503("503 UNAVAILABLE"))

    secondary = _make_anthropic_provider()
    secondary.name = "anthropic"

    fb = FallbackProvider([
        (primary, "gemini-4-neon"),
        (secondary, "claude-sonnet-4-5"),
    ])

    hybrid = {"type": "enabled", "budget_tokens": 4096, "level": "medium"}
    asyncio.run(
        fb.complete(
            model="gemini-4-neon",
            max_tokens=1024,
            system="sys",
            tools=[],
            messages=[{"role": "user", "content": "hi"}],
            thinking=hybrid,
        )
    )
    # Primary saw the hybrid dict (with level); Anthropic received it sanitized.
    assert primary.complete.call_args.kwargs["thinking"] == hybrid
    assert secondary.client.messages.create.call_args.kwargs["thinking"] == {
        "type": "enabled",
        "budget_tokens": 4096,
    }
