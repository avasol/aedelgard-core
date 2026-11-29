"""Acceptance tests for GeminiProvider token normalization (1.28.84-mind).

Google's generateContent usageMetadata.promptTokenCount INCLUDES
cachedContentTokenCount (the same way OpenAI's prompt_tokens includes
cached_tokens). GeminiProvider must report uncached input_tokens
(max(promptTokenCount - cachedContentTokenCount, 0)) and cache_read_input_tokens
separately so _log_usage, cost_ledger, and /status compare like with like and
never bill cached tokens twice. Meanwhile response_status.record() must report
full context_tokens (uncached input + cache_read) on normalized Gemini responses
while preserving legacy synthetic fixture behavior.
"""
import asyncio
import json
import os
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

try:
    import httpx as _httpx  # noqa: F401
except ModuleNotFoundError:
    sys.modules["httpx"] = NS(
        Timeout=lambda *a, **k: NS(read=k.get("read"), connect=k.get("connect")),
        AsyncClient=lambda *a, **k: NS(),
        TimeoutException=TimeoutError,
        ConnectError=ConnectionError,
        RemoteProtocolError=OSError,
    )

from harness.providers import GeminiProvider  # noqa: E402
from harness import response_status as rs  # noqa: E402


class _FakeResp:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, usage_meta):
        self.usage_meta = usage_meta

    async def post(self, url, json=None, headers=None, timeout=None):
        if url.endswith("/cachedContents"):
            return _FakeResp(200, {"name": "cachedContents/gem-cache-1"})
        return _FakeResp(
            200,
            {
                "candidates": [
                    {
                        "content": {"parts": [{"text": "hello"}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": self.usage_meta,
                "modelVersion": "gemini-4-argon",
            },
        )


def test_gemini_provider_subtracts_cached_tokens_from_prompt_token_count():
    prov = GeminiProvider(api_key="test-key", model="gemini-4-argon")
    prov._client = _FakeClient(
        {
            "promptTokenCount": 1000,
            "cachedContentTokenCount": 800,
            "candidatesTokenCount": 50,
            "thoughtsTokenCount": 10,
        }
    )
    resp = asyncio.run(
        prov.complete(
            model="gemini-4-argon",
            max_tokens=128,
            system=[{"type": "text", "text": "sys"}],
            tools=[],
            messages=[{"role": "user", "content": "hi"}],
        )
    )
    assert resp.usage.input_tokens == 200
    assert resp.usage.cache_read_input_tokens == 800
    assert resp.usage.output_tokens == 60
    assert getattr(resp.usage, "input_tokens_normalized", False) is True
    assert prov.usage(resp) == {
        "input": 200,
        "cache_read": 800,
        "cache_write": 0,
        "output": 60,
    }


def test_gemini_provider_clamps_uncached_input_at_zero():
    prov = GeminiProvider(api_key="test-key", model="gemini-4-argon")
    prov._client = _FakeClient(
        {
            "promptTokenCount": 500,
            "cachedContentTokenCount": 600,
            "candidatesTokenCount": 12,
        }
    )
    resp = asyncio.run(
        prov.complete(
            model="gemini-4-argon",
            max_tokens=64,
            system=[],
            tools=[],
            messages=[{"role": "user", "content": "hi"}],
        )
    )
    assert resp.usage.input_tokens == 0
    assert resp.usage.cache_read_input_tokens == 600
    assert prov.usage(resp)["input"] == 0


def test_response_status_reports_total_context_for_normalized_gemini_response(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "heading", lambda a: "next-ui")
    # Use a pre-Gemini-4 model so the explicit /cachedContents path runs and exercises cache_write == 36000
    prov = GeminiProvider(api_key="test-key", model="gemini-3.1-pro-preview")
    prov._client = _FakeClient(
        {
            "promptTokenCount": 40000,
            "cachedContentTokenCount": 36000,
            "candidatesTokenCount": 300,
        }
    )
    # Trigger explicit cache creation path too so cache_write == 36000
    resp = asyncio.run(
        prov.complete(
            model="gemini-3.1-pro-preview",
            max_tokens=128,
            system=[{"type": "text", "text": "x" * 5000, "cache_control": {"type": "ephemeral"}}],
            tools=[],
            messages=[{"role": "user", "content": "hi"}],
        )
    )
    assert resp.usage.input_tokens == 4000
    assert resp.usage.cache_read_input_tokens == 36000
    assert resp.usage.cache_creation_input_tokens == 36000

    agent = NS(
        memory=NS(memory_dir=tmp_path / "memory"),
        provider=prov,
        model="gemini-3.1-pro-preview",
    )

    @rs.with_status
    async def _turn(self):
        rs.record(self, resp)
        return "done"

    reply = asyncio.run(_turn(agent))
    # Must equal promptTokenCount (4000 + 36000 = 40000), never 4000 and never 76000
    assert reply.status["context_tokens"] == 40000
