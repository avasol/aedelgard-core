"""THE CACHE LEARNS — a Gemini model that refuses explicit caching is asked once.

Found live 2026-10-15 (end-to-end probe through GeminiProvider.complete with the
real 30-tool prompt): gemini-4-argon answers every cachedContents POST with
400 "Explicit caching is not supported for models/gemini-4-argon." The provider
logged a warning and retried cache creation on EVERY call — a wasted round trip
and a log line per turn. Its implicit cache works (cachedContentTokenCount
>0), so nothing is lost by not asking again.

Law: the provider learns per model, the same way it learns _requires_thinking —
after one 'not supported' refusal it never POSTs cachedContents for that model
again in this provider's life, and it warns at most once. Other models are
unaffected. A transient failure (e.g. 500) is NOT learned.
"""
import asyncio
import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from harness.providers import GeminiProvider  # noqa: E402

STABLE = "x" * 5000  # above the 4000-char cache floor


class _Resp:
    def __init__(self, status, payload=None, text=None):
        import json
        self.status_code = status
        self._payload = payload or {}
        self.text = text if text is not None else json.dumps(self._payload)

    def json(self):
        return self._payload


_OK = {"candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}],
       "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 1}}
_UNSUPPORTED = ('{"error": {"code": 400, "message": "Explicit caching is not supported '
                'for models/%s.", "status": "INVALID_ARGUMENT"}}')


class _Client:
    """Records every POST; cachedContents answers per the given rule."""

    def __init__(self, cache_rule):
        self.cache_rule = cache_rule
        self.cache_posts = []
        self.gen_posts = []

    async def post(self, url, json=None, headers=None, timeout=None):
        if url.endswith("/cachedContents"):
            model = json["model"].split("/", 1)[1]
            self.cache_posts.append(model)
            return self.cache_rule(model)
        self.gen_posts.append((url, json))
        return _Resp(200, _OK)


def _call(p, model):
    return asyncio.run(p.complete(
        model=model, max_tokens=64,
        system=[{"type": "text", "text": STABLE, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": "dynamic"}],
        tools=[], messages=[{"role": "user", "content": "hi"}]))


def _provider(rule):
    p = GeminiProvider(api_key="test-key", model="gemini-3.5-flash-exp")
    p._client = _Client(rule)
    return p


def _refuse_unsupported(model):
    if model == "gemini-3.5-flash-exp":
        return _Resp(400, text=_UNSUPPORTED % model)
    return _Resp(200, {"name": f"cachedContents/{model}-1"})


def test_unsupported_model_is_asked_once():
    p = _provider(_refuse_unsupported)
    for _ in range(3):
        r = _call(p, "gemini-3.5-flash-exp")
        assert r.stop_reason == "end_turn"
    assert p._client.cache_posts == ["gemini-3.5-flash-exp"]
    assert len(p._client.gen_posts) == 3


def test_uncached_calls_still_carry_system_and_answer():
    p = _provider(_refuse_unsupported)
    _call(p, "gemini-3.5-flash-exp")
    _call(p, "gemini-3.5-flash-exp")
    for _url, body in p._client.gen_posts:
        assert "cachedContent" not in body
        assert STABLE in body["systemInstruction"]["parts"][0]["text"]


def test_warns_at_most_once(caplog):
    p = _provider(_refuse_unsupported)
    with caplog.at_level(logging.INFO):
        for _ in range(3):
            _call(p, "gemini-3.5-flash-exp")
    warns = [r for r in caplog.records
             if r.levelno >= logging.WARNING and "cach" in r.getMessage().lower()]
    assert len(warns) <= 1


def test_other_models_keep_explicit_caching():
    p = _provider(_refuse_unsupported)
    _call(p, "gemini-3.5-flash-exp")
    _call(p, "gemini-3.1-pro-preview")
    assert p._client.cache_posts == ["gemini-3.5-flash-exp", "gemini-3.1-pro-preview"]
    assert p._client.gen_posts[-1][1].get("cachedContent") == "cachedContents/gemini-3.1-pro-preview-1"


def test_transient_failure_is_not_learned():
    p = _provider(lambda m: _Resp(500, text='{"error": {"code": 500, "message": "internal"}}'))
    _call(p, "gemini-3.5-flash-exp")
    _call(p, "gemini-3.5-flash-exp")
    assert p._client.cache_posts == ["gemini-3.5-flash-exp", "gemini-3.5-flash-exp"]
