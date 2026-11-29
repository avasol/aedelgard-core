"""Wave 2 wiring acceptance tests: OpenAI Sol 6.2+ /v1/responses, Gemini 4
implicit caching + thinkingLevel, and Three-Tier Turn Routing.

Spec: docs/SPEC_sol62_gemini4_tier_routing.md.
Protected contract — worker drones may never edit this file.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from harness import provider_table, tier_routing
from harness.providers import GeminiProvider
from harness.reasoning_contract import normalize
from tests.test_openai_provider import _FakeHTTPResponse, _complete, _provider

TOOLS = [
    {
        "name": "read_file",
        "description": "read",
        "input_schema": {"type": "object", "properties": {}},
    }
]

BOTH_OAI = {
    "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
    "output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}],
    "usage": {"prompt_tokens": 10, "completion_tokens": 3},
}

GEM_OK = {
    "candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}],
    "usageMetadata": {"promptTokenCount": 120, "cachedContentTokenCount": 90, "candidatesTokenCount": 5},
}

STABLE = "S" * 5000


class _SeqClient:
    """Fake async HTTP client returning scripted responses and recording calls."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    async def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json))
        if len(self._responses) > 1:
            return self._responses.pop(0)
        return self._responses[0]


# ── 1. OpenAI Sol 6.2+ /v1/responses routing & 400 fallback ──────────────────

@pytest.mark.parametrize("model", ["gpt-6.2-sol", "gpt-6.2-terra", "gpt-6.2-luna", "gpt-6.2-astra", "gpt-7-sol"])
def test_openai_sol62_plus_routes_tools_to_responses(monkeypatch, model):
    monkeypatch.setattr(provider_table, "reasoning_for", lambda *a, **k: normalize({}))
    p = _provider(_FakeHTTPResponse(200, BOTH_OAI), model=model)
    _complete(p, model=model, tools=TOOLS, thinking=None)
    assert p._client.last_url.endswith("/responses")
    assert p._client.last_json.get("tools")


def test_openai_chat_400_tools_responses_retries_and_learns(monkeypatch):
    monkeypatch.setattr(provider_table, "reasoning_for", lambda *a, **k: normalize({}))
    p = _provider(_FakeHTTPResponse(200, BOTH_OAI), model="gpt-5-future")
    err_400 = _FakeHTTPResponse(
        400,
        text='{"error":{"message":"Function tools with reasoning_effort are not supported on /v1/chat/completions; use /v1/responses instead."}}',
    )
    ok_200 = _FakeHTTPResponse(200, BOTH_OAI)
    client = _SeqClient([err_400, ok_200, ok_200])
    p._client = client

    res1 = _complete(p, model="gpt-5-future", tools=TOOLS, thinking=None)
    assert res1.stop_reason == "end_turn"
    assert client.calls[0][0].endswith("/chat/completions")
    assert client.calls[1][0].endswith("/responses")
    assert "gpt-5-future" in p._use_responses_endpoint

    # Second call goes directly to /v1/responses without hitting chat first
    _complete(p, model="gpt-5-future", tools=TOOLS, thinking=None)
    assert client.calls[2][0].endswith("/responses")


# ── 2. Gemini 4 implicit caching, volatile isolation & thinkingLevel ─────────

@pytest.mark.parametrize("model", ["gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-argon"])
def test_gemini4_skips_explicit_cache_and_keeps_system_instruction_pure(model):
    p = GeminiProvider(api_key="test-key", model=model)
    client = _SeqClient([_FakeHTTPResponse(200, GEM_OK)])
    p._client = client

    res = asyncio.run(
        p.complete(
            model=model,
            max_tokens=1024,
            system=[
                {"type": "text", "text": STABLE, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": "Current date/time: 2026-11-20 14:55"},
            ],
            tools=TOOLS,
            messages=[{"role": "user", "content": "hello"}],
            thinking={"type": "enabled", "budget_tokens": 4096, "level": "medium"},
        )
    )
    assert res.stop_reason == "end_turn"
    # Zero /cachedContents POSTs
    assert len(client.calls) == 1
    url, body = client.calls[0]
    assert url.endswith(f"/models/{model}:generateContent")
    assert "cachedContent" not in body
    # systemInstruction holds ONLY stable text — never volatile timestamp
    sys_text = body["systemInstruction"]["parts"][0]["text"]
    assert STABLE in sys_text
    assert "Current date/time" not in sys_text
    # Dynamic block injected into first user turn
    first_user_parts = body["contents"][0]["parts"]
    assert any("Current date/time" in part.get("text", "") for part in first_user_parts)
    # thinkingLevel wired cleanly
    assert body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "medium"}


def test_gemini4_plain_string_system_not_duplicated_into_contents():
    p = GeminiProvider(api_key="test-key", model="gemini-4-hydrogen")
    client = _SeqClient([_FakeHTTPResponse(200, GEM_OK)])
    p._client = client

    asyncio.run(
        p.complete(
            model="gemini-4-hydrogen",
            max_tokens=512,
            system="You are a concise planner.",
            tools=[],
            messages=[{"role": "user", "content": "plan this"}],
            thinking=None,
        )
    )
    _, body = client.calls[0]
    assert body["systemInstruction"] == {"parts": [{"text": "You are a concise planner."}]}
    user_texts = [part.get("text", "") for part in body["contents"][0]["parts"]]
    assert user_texts == ["plan this"]
    assert "thinkingConfig" not in body["generationConfig"]


def test_gemini4_thinking_level_xhigh_and_400_retry_learning():
    p = GeminiProvider(api_key="test-key", model="gemini-4-carbon")
    err = _FakeHTTPResponse(400, text='{"error":{"message":"Invalid value for thinkingLevel in thinkingConfig"}}')
    ok = _FakeHTTPResponse(200, GEM_OK)
    client = _SeqClient([err, ok, ok])
    p._client = client

    res = asyncio.run(
        p.complete(
            model="gemini-4-carbon",
            max_tokens=16384,
            system="sys",
            tools=[],
            messages=[{"role": "user", "content": "deep thought"}],
            thinking={"type": "enabled", "budget_tokens": 32768, "level": "xhigh"},
        )
    )
    assert res.stop_reason == "end_turn"
    assert client.calls[0][1]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "xhigh"}
    assert "thinkingConfig" not in client.calls[1][1]["generationConfig"]
    assert "gemini-4-carbon" in p._requires_thinking

    # Subsequent call omits thinkingConfig immediately
    asyncio.run(
        p.complete(
            model="gemini-4-carbon",
            max_tokens=16384,
            system="sys",
            tools=[],
            messages=[{"role": "user", "content": "again"}],
            thinking={"type": "enabled", "budget_tokens": 32768, "level": "xhigh"},
        )
    )
    assert "thinkingConfig" not in client.calls[2][1]["generationConfig"]


# ── 3. FallbackProvider colon-qualified rung labels in tier_routing ──────────

def test_tier_routing_fallback_colon_qualified_rung_labels():
    fb_openai = SimpleNamespace(
        name="fallback",
        _rungs=[SimpleNamespace(label="openai:<primary>", model=None)],
    )
    fb_bedrock = SimpleNamespace(
        name="fallback",
        _rungs=[SimpleNamespace(label="bedrock:<primary>", model=None)],
    )
    fb_gemini = SimpleNamespace(
        name="fallback",
        _rungs=[SimpleNamespace(label="gemini:<primary>", model=None)],
    )
    assert tier_routing.provider_accepts_model(fb_openai, "gemini-4-hydrogen") is False
    assert tier_routing.provider_accepts_model(fb_openai, "gpt-6.2-sol") is True
    assert tier_routing.provider_accepts_model(fb_bedrock, "gemini-4-hydrogen") is False
    assert tier_routing.provider_accepts_model(fb_bedrock, "amazon.nova-pro-v1:0") is True
    assert tier_routing.provider_accepts_model(fb_gemini, "gemini-4-hydrogen") is True
    assert tier_routing.provider_accepts_model(fb_gemini, "gpt-6.2-sol") is False


# ── 4. Agent three-tier turn routing & _get_supreme_model override ───────────

def _make_stub_agent(tmp_path, monkeypatch, provider_name="gemini", model="gemini-4-neon"):
    from harness.agent import GaladrielAgent
    from harness.memory import MemoryManager

    cfg = tmp_path / "config"
    mem = tmp_path / "memory"
    cfg.mkdir()
    mem.mkdir()
    (cfg / "SOUL.md").write_text("Test soul", encoding="utf-8")

    captured = []

    class _FakeProvider:
        name = provider_name
        default_model = model

        async def complete(self, **kwargs):
            captured.append(kwargs)
            block = SimpleNamespace(type="text", text="done")
            usage = SimpleNamespace(
                input_tokens=10,
                output_tokens=2,
                cache_read_input_tokens=0,
                cache_creation_input_tokens=0,
            )
            return SimpleNamespace(
                content=[block],
                stop_reason="end_turn",
                usage=usage,
                model=kwargs.get("model"),
            )

        def usage(self, raw):
            return {"input": 10, "cache_read": 0, "cache_write": 0, "output": 2}

    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(mem))
    monkeypatch.setattr("harness.agent.make_provider", lambda **kw: _FakeProvider())
    ag = GaladrielAgent(
        api_key="test-key",
        model=model,
        config_dir=str(cfg),
        memory_dir=str(mem),
        debug_dir=str(tmp_path / "debug"),
    )
    ag.thinking_budget = 4096
    return ag, captured


def test_agent_respond_routes_tiers_without_mutating_agent_model(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_HEARTBEAT_MODEL", "gemini-4-hydrogen")
    monkeypatch.delenv("AGENT_HEARTBEAT_THINKING_LEVEL", raising=False)
    monkeypatch.setenv("AGENT_REFLECTION_MODEL", "gemini-4-carbon")
    monkeypatch.setenv("AGENT_REFLECTION_THINKING_LEVEL", "xhigh")
    monkeypatch.setenv("AGENT_INTERACTIVE_THINKING_LEVEL", "medium")
    monkeypatch.delenv("AGENT_INTERACTIVE_MODEL", raising=False)

    ag, captured = _make_stub_agent(tmp_path, monkeypatch)

    asyncio.run(ag.respond("[SYSTEM:HEARTBEAT:WATCH] check", channel_id="heartbeat", origin="system"))
    assert captured[-1]["model"] == "gemini-4-hydrogen"
    assert captured[-1]["thinking"] is None
    assert ag.model == "gemini-4-neon"
    assert ag.thinking_budget == 4096

    asyncio.run(ag.respond("[SYSTEM:REFLECTION] ponder", channel_id="reflection", origin="system"))
    assert captured[-1]["model"] == "gemini-4-carbon"
    assert captured[-1]["thinking"]["level"] == "xhigh"
    assert ag.model == "gemini-4-neon"

    asyncio.run(ag.respond("normal question", channel_id="tower", origin="user"))
    assert captured[-1]["model"] == "gemini-4-neon"
    assert captured[-1]["thinking"]["level"] == "medium"
    assert ag.model == "gemini-4-neon"


def test_get_supreme_model_honours_env_override_before_palantir(monkeypatch):
    from harness import agent as agent_mod

    monkeypatch.setattr(agent_mod, "_aedelsten_provider_scope", lambda: "google")
    called = []
    monkeypatch.setattr(agent_mod, "_query_aedelsten", lambda **kw: called.append(kw) or [])
    monkeypatch.setenv("AGENT_REFLECTION_MODEL", "gemini-4-carbon")
    monkeypatch.delenv("AGENT_SUPREME_MODEL", raising=False)

    assert agent_mod._get_supreme_model() == "gemini-4-carbon"
    assert called == []

    # Cross-vendor override must be ignored
    monkeypatch.setattr(agent_mod, "_aedelsten_provider_scope", lambda: "anthropic")
    res = agent_mod._get_supreme_model()
    assert res != "gemini-4-carbon"
    assert len(called) == 1
