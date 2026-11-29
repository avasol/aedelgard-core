"""THE COMPATIBLE DIALECT — offline contract tests (SPEC_compatible_dialect.md).

Everything here runs without a network: httpx is replaced by a fake client.
The sharp edges under guard:
  * tool-call IDs round-trip VERBATIM (orphan-repair depends on it),
  * malformed argument JSON degrades to {"_raw": ...}, never a crash,
  * 401 -> ProviderAuthError (THE HONEST DOOR), other statuses carry
    .status_code for _is_fallback_worthy,
  * usage normalisation credits cached_tokens as cache_read, cache_write=0.
"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.providers import (  # noqa: E402
    CustomEndpointProvider,
    LocalProvider,
    OpenAIProvider,
    ProviderAuthError,
    _anthropic_messages_to_openai,
    _anthropic_tools_to_openai,
)


# ── translation: tools ───────────────────────────────────────────────────

def test_tools_translation_strips_cache_control():
    tools = [{"name": "run_shell", "description": "shell",
              "input_schema": {"type": "object",
                               "properties": {"command": {"type": "string"}}},
              "cache_control": {"type": "ephemeral"}}]
    out = _anthropic_tools_to_openai(tools)
    assert out == [{"type": "function", "function": {
        "name": "run_shell", "description": "shell",
        "parameters": {"type": "object",
                       "properties": {"command": {"type": "string"}}}}}]


def test_tools_translation_skips_malformed_entries():
    assert _anthropic_tools_to_openai([{"no_name": True}, "junk"]) == []
    assert _anthropic_tools_to_openai(None) == []


# ── translation: messages ────────────────────────────────────────────────

def test_plain_string_messages_pass_through():
    msgs = [{"role": "user", "content": "hello"}]
    assert _anthropic_messages_to_openai(msgs) == [
        {"role": "user", "content": "hello"}]


def test_tool_use_and_result_ids_round_trip_verbatim():
    msgs = [
        {"role": "assistant", "content": [
            {"type": "text", "text": "checking"},
            {"type": "tool_use", "id": "toolu_ABC123",
             "name": "run_shell", "input": {"command": "ls"}},
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_ABC123",
             "content": "file.txt"},
        ]},
    ]
    out = _anthropic_messages_to_openai(msgs)
    assert out[0]["role"] == "assistant"
    assert out[0]["content"] == "checking"
    tc = out[0]["tool_calls"][0]
    assert tc["id"] == "toolu_ABC123"          # VERBATIM — never minted
    assert tc["function"]["name"] == "run_shell"
    assert json.loads(tc["function"]["arguments"]) == {"command": "ls"}
    assert out[1] == {"role": "tool", "tool_call_id": "toolu_ABC123",
                      "content": "file.txt"}


def test_tool_result_block_content_flattens_to_text():
    msgs = [{"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1",
         "content": [{"type": "text", "text": "a"},
                     {"type": "text", "text": "b"}]},
        {"type": "text", "text": "and my question"},
    ]}]
    out = _anthropic_messages_to_openai(msgs)
    assert out[0] == {"role": "tool", "tool_call_id": "t1", "content": "a\nb"}
    assert out[1] == {"role": "user", "content": "and my question"}


def test_image_blocks_become_data_uris():
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": "what is this"},
        {"type": "image", "source": {"type": "base64",
                                     "media_type": "image/png", "data": "AAAA"}},
    ]}]
    out = _anthropic_messages_to_openai(msgs)
    parts = out[0]["content"]
    assert parts[0] == {"type": "text", "text": "what is this"}
    assert parts[1]["image_url"]["url"] == "data:image/png;base64,AAAA"


def test_assistant_tool_use_only_has_null_content():
    msgs = [{"role": "assistant", "content": [
        {"type": "tool_use", "id": "t9", "name": "f", "input": {}}]}]
    out = _anthropic_messages_to_openai(msgs)
    assert out[0]["content"] is None
    assert out[0]["tool_calls"][0]["id"] == "t9"


# ── the fake wire ────────────────────────────────────────────────────────

class _FakeHTTPResponse:
    def __init__(self, status_code, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text or json.dumps(self._payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("HTTP %s" % self.status_code)


class _FakeAsyncClient:
    def __init__(self, response):
        self.response = response
        self.last_url = None
        self.last_json = None
        self.last_headers = None

    async def post(self, url, json=None, headers=None):
        self.last_url = url
        self.last_json = json
        self.last_headers = headers
        return self.response

    async def get(self, url, headers=None):
        self.last_url = url
        self.last_headers = headers
        return self.response


def _ok(text="ok"):
    return _FakeHTTPResponse(200, {
        "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 3}})


def _provider(response, **kw):
    kw.setdefault("api_key", "sk-test")
    kw.setdefault("model", "test-model")
    p = OpenAIProvider(**kw)
    p._client = _FakeAsyncClient(response)
    return p


def _complete(p, **kw):
    kw.setdefault("model", "claude-fable-5")
    kw.setdefault("max_tokens", 512)
    kw.setdefault("system", [{"type": "text", "text": "be brief"}])
    kw.setdefault("tools", [])
    kw.setdefault("messages", [{"role": "user", "content": "hi"}])
    return asyncio.run(p.complete(**kw))


# ── complete(): the shim ─────────────────────────────────────────────────

# ── THE SUPREME DIAL: reasoning_effort, gated honestly ───────────────────

def test_reasoning_effort_sent_for_o_series_and_gpt5():
    resp = _FakeHTTPResponse(200, {
        "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    })
    p = _provider(resp, model="gpt-5.6-sol")
    _complete(p, thinking={"type": "enabled", "budget_tokens": 4096})
    assert p._client.last_json["reasoning_effort"] == "medium"


def test_reasoning_effort_absent_when_thinking_falsy():
    resp = _FakeHTTPResponse(200, {
        "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    })
    p = _provider(resp, model="gpt-5.6-sol")
    _complete(p, thinking=None)
    assert "reasoning_effort" not in p._client.last_json


def test_reasoning_effort_never_sent_to_non_reasoning_model():
    """gpt-4o and every OpenAI-compatible dialect server 400 on an
    unrecognised field — this must never be sent to a model that isn't
    a known reasoning-capable family, even with thinking enabled."""
    resp = _FakeHTTPResponse(200, {
        "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    })
    p = _provider(resp, model="gpt-4o")
    _complete(p, thinking={"type": "enabled", "budget_tokens": 4096})
    assert "reasoning_effort" not in p._client.last_json


def test_reasoning_effort_never_sent_to_compatible_dialect_servers():
    """Even a model NAMED o1/gpt-5 on a non-OpenAI endpoint (Groq, a proxy,
    a typo'd base_url) must not get the param — api.openai.com only."""
    resp = _FakeHTTPResponse(200, {
        "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    })
    p = _provider(resp, model="o4-mini",
                  base_url="https://api.groq.com/openai/v1")
    _complete(p, thinking={"type": "enabled", "budget_tokens": 4096})
    assert "reasoning_effort" not in p._client.last_json


def test_effort_from_budget_tiers():
    assert OpenAIProvider._effort_from_budget(0) is None
    assert OpenAIProvider._effort_from_budget(None) is None
    assert OpenAIProvider._effort_from_budget(1024) == "low"
    assert OpenAIProvider._effort_from_budget(2048) == "low"
    assert OpenAIProvider._effort_from_budget(4096) == "medium"
    assert OpenAIProvider._effort_from_budget(8192) == "medium"
    assert OpenAIProvider._effort_from_budget(16384) == "high"


def test_supports_reasoning_effort_gate():
    assert OpenAIProvider(api_key="k", model="o3-mini")._supports_reasoning_effort()
    assert OpenAIProvider(api_key="k", model="gpt-5.6-sol")._supports_reasoning_effort()
    assert not OpenAIProvider(api_key="k", model="gpt-4o")._supports_reasoning_effort()
    assert not OpenAIProvider(
        api_key="k", model="o4-mini",
        base_url="https://api.groq.com/openai/v1",
    )._supports_reasoning_effort()


def test_text_response_shim():
    resp = _FakeHTTPResponse(200, {
        "choices": [{"message": {"content": "hello there"},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 3},
    })
    p = _provider(resp)
    out = _complete(p)
    assert out.stop_reason == "end_turn"
    assert out.content[0].type == "text"
    assert out.content[0].text == "hello there"
    assert p.usage(out) == {"input": 10, "cache_read": 0,
                            "cache_write": 0, "output": 3}
    # system flattened into the first message
    assert p._client.last_json["messages"][0] == {
        "role": "system", "content": "be brief"}


def test_tool_call_response_and_cached_tokens():
    resp = _FakeHTTPResponse(200, {
        "choices": [{"message": {"content": None, "tool_calls": [
            {"id": "call_XYZ", "type": "function",
             "function": {"name": "run_shell",
                          "arguments": "{\"command\": \"ls\"}"}}]},
            "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 9,
                  "prompt_tokens_details": {"cached_tokens": 80}},
    })
    p = _provider(resp)
    out = _complete(p)
    assert out.stop_reason == "tool_use"
    blk = out.content[0]
    assert blk.type == "tool_use"
    assert blk.id == "call_XYZ"                # verbatim, feeds tool_result
    assert blk.input == {"command": "ls"}
    # prompt_tokens (100) INCLUDES the 80 cached: report 20 fresh + 80 read,
    # the Anthropic-shaped split the cost panel expects (2026-09-07).
    assert p.usage(out) == {"input": 20, "cache_read": 80,
                            "cache_write": 0, "output": 9}


def test_malformed_arguments_degrade_not_crash():
    resp = _FakeHTTPResponse(200, {
        "choices": [{"message": {"tool_calls": [
            {"id": "call_1", "type": "function",
             "function": {"name": "f", "arguments": "{not json"}}]},
            "finish_reason": "tool_calls"}],
        "usage": {},
    })
    out = _complete(_provider(resp))
    assert out.content[0].input == {"_raw": "{not json"}


def test_length_finish_reason_maps_to_max_tokens():
    resp = _FakeHTTPResponse(200, {
        "choices": [{"message": {"content": "trunc"},
                     "finish_reason": "length"}],
        "usage": {},
    })
    assert _complete(_provider(resp)).stop_reason == "max_tokens"


def test_401_raises_provider_auth_error():
    with pytest.raises(ProviderAuthError):
        _complete(_provider(_FakeHTTPResponse(401, text="no")))


def test_5xx_carries_status_code_for_the_ladder():
    with pytest.raises(RuntimeError) as ei:
        _complete(_provider(_FakeHTTPResponse(503, text="down")))
    assert getattr(ei.value, "status_code", None) == 503


# ── construction contracts ───────────────────────────────────────────────

def test_openai_default_base_needs_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    with pytest.raises(RuntimeError):
        OpenAIProvider()


def test_openai_max_tokens_param_by_endpoint():
    p = OpenAIProvider(api_key="k", model="m")
    assert p._max_tokens_param() == "max_completion_tokens"
    q = OpenAIProvider(api_key="k", model="m",
                       base_url="https://api.groq.com/openai/v1")
    assert q._max_tokens_param() == "max_tokens"


def test_local_is_keyless_but_needs_model(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    p = LocalProvider(model="llama3.1")
    assert p.base_url == "http://localhost:11434/v1"
    assert p.api_key == "local"
    with pytest.raises(RuntimeError):
        LocalProvider()          # no model anywhere -> honest refusal


def test_custom_requires_base_url(monkeypatch):
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    with pytest.raises(RuntimeError):
        CustomEndpointProvider(api_key="k", model="m")
    p = CustomEndpointProvider(api_key="k", model="m",
                               base_url="https://openrouter.ai/api/v1")
    assert p.base_url == "https://openrouter.ai/api/v1"


# ── model selection: honour ours, ignore theirs ──────────────────────────

def test_anthropic_id_falls_back_to_default_model():
    p = _provider(_ok(), model="gpt-4o-mini")
    _complete(p, model="claude-sonnet-5")
    assert p._client.last_json["model"] == "gpt-4o-mini"


def test_caller_named_openai_model_is_honoured():
    p = _provider(_ok(), model="gpt-4o-mini")
    _complete(p, model="gpt-5.6-terra")
    assert p._client.last_json["model"] == "gpt-5.6-terra"


def test_compatible_server_honours_any_caller_model():
    p = _provider(_ok(), base_url="http://localhost:11434/v1", model="llama3")
    _complete(p, model="qwen2.5-coder")
    assert p._client.last_json["model"] == "qwen2.5-coder"


# ── automatic caching hints ──────────────────────────────────────────────

def test_prompt_cache_key_is_stable_and_openai_only():
    p = _provider(_ok())
    _complete(p)
    k1 = p._client.last_json["prompt_cache_key"]
    _complete(p)
    assert p._client.last_json["prompt_cache_key"] == k1
    _complete(p, system=[{"type": "text", "text": "different soul"}])
    assert p._client.last_json["prompt_cache_key"] != k1

    q = _provider(_ok(), base_url="http://localhost:11434/v1", model="llama3")
    _complete(q)
    assert "prompt_cache_key" not in q._client.last_json


def test_max_tokens_param_by_endpoint():
    p = _provider(_ok())
    _complete(p)
    assert "max_completion_tokens" in p._client.last_json
    q = _provider(_ok(), base_url="https://openrouter.ai/api/v1", model="x")
    _complete(q)
    assert "max_tokens" in q._client.last_json


# ── reasoning_effort, gated honestly ─────────────────────────────────────

def test_reasoning_effort_sent_for_reasoning_families():
    p = _provider(_ok(), model="gpt-5.6-sol")
    _complete(p, thinking={"type": "enabled", "budget_tokens": 16000})
    assert p._client.last_json["reasoning_effort"] == "high"


def test_tools_do_not_force_reasoning_off():
    p = _provider(_ok(), model="gpt-5.6-luna")
    tools = [{"name": "f", "description": "d", "input_schema": {"type": "object"}}]
    _complete(p, tools=tools, thinking={"budget_tokens": 16000})
    assert p._client.last_json["reasoning_effort"] == "high"
    _complete(p, tools=tools, thinking=None)
    assert "reasoning_effort" not in p._client.last_json


def test_reasoning_error_does_not_silently_retry_with_none():
    p = _provider(_FakeHTTPResponse(400, text="reasoning_effort invalid"), model="gpt-5.6-luna")
    tools = [{"name": "f", "input_schema": {"type": "object"}}]
    with pytest.raises(RuntimeError):
        _complete(p, tools=tools, thinking={"budget_tokens": 16000})
    assert p._client.last_json["reasoning_effort"] == "high"


def test_reasoning_effort_uses_the_model_actually_sent():
    p = _provider(_ok(), model="gpt-4o-mini")
    _complete(p, model="o4-mini", thinking={"type": "enabled", "budget_tokens": 1000})
    assert p._client.last_json["reasoning_effort"] == "low"


def test_reasoning_effort_absent_when_thinking_falsy_or_non_reasoning():
    p = _provider(_ok(), model="gpt-5.6-sol")
    _complete(p, thinking=None)
    assert "reasoning_effort" not in p._client.last_json
    q = _provider(_ok(), model="gpt-4o-mini")
    _complete(q, thinking={"type": "enabled", "budget_tokens": 16000})
    assert "reasoning_effort" not in q._client.last_json


def test_reasoning_effort_never_sent_to_compatible_servers():
    p = _provider(_ok(), base_url="https://api.groq.com/openai/v1", model="o3-ish")
    _complete(p, thinking={"type": "enabled", "budget_tokens": 16000})
    assert "reasoning_effort" not in p._client.last_json


# ── list_models: the /model dial ─────────────────────────────────────────

def test_list_models_filters_non_brains_on_openai_com():
    p = _provider(_FakeHTTPResponse(200, {"data": [
        {"id": "gpt-5.6-terra", "created": 1800000000},
        {"id": "text-embedding-3-large", "created": 1700000000},
        {"id": "gpt-4o-mini-tts", "created": 1750000000},
        {"id": "o4-mini", "created": 1790000000},
        {"id": "whisper-1", "created": 1600000000},
        {"id": "gpt-image-1", "created": 1760000000},
    ]}))
    out = asyncio.run(p.list_models())
    assert [m["id"] for m in out] == ["gpt-5.6-terra", "o4-mini"]
    assert p._client.last_url.endswith("/models")


def test_list_models_unfiltered_on_compatible_servers():
    p = _provider(_FakeHTTPResponse(200, {"data": [{"id": "llama3"}, {"id": "qwen2.5"}]}),
                  base_url="http://localhost:11434/v1", model="llama3")
    assert {m["id"] for m in asyncio.run(p.list_models())} == {"llama3", "qwen2.5"}


def test_list_models_401_is_terminal():
    p = _provider(_FakeHTTPResponse(401, text="no"))
    with pytest.raises(ProviderAuthError):
        asyncio.run(p.list_models())


@pytest.mark.parametrize('text', ['', 'Judge this screenshot'])
def test_responses_preserves_user_screenshot(text):
    from harness.providers import _anthropic_messages_to_responses_input
    blocks = ([{'type': 'text', 'text': text}] if text else []) + [
        {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': 'cG5n'}}]
    result = _anthropic_messages_to_responses_input([{'role': 'user', 'content': blocks}])
    assert result == [{'role': 'user', 'content':
        ([{'type': 'input_text', 'text': text}] if text else []) +
        [{'type': 'input_image', 'image_url': 'data:image/png;base64,cG5n'}]}]


def test_responses_preserves_url_image():
    from harness.providers import _anthropic_messages_to_responses_input
    result = _anthropic_messages_to_responses_input([{'role': 'user', 'content': [
        {'type': 'image', 'source': {'type': 'url', 'url': 'https://example.org/test.png'}}]}])
    assert result[0]['content'][0] == {'type': 'input_image', 'image_url': 'https://example.org/test.png'}
