"""Acceptance tests for SPEC_unified_cache_ui.md:
1. Canonical cache_mode_for() + cache_state() in harness/prompt_anatomy.py
2. Both /api/prompt/anatomy and /api/usage emit the same cache descriptor
3. /api/model fills caching="automatic" for Gemini 4 when catalogue omits it
4. Prompt Studio (tower/static/signal-prompt.js) uses livery-safe semantic green
   for Read from cache, renders an inline legend, and adapts caption/window to
   implicit vs explicit vs none caching
5. Converse right pop-in panel (tower/templates/chat.html) renders #mCacheMode
   from /api/usage .cache, syncs context window, and refreshes on unfold.
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from _prompt_body import make_tower
from harness import prompt_anatomy

ROOT = Path(__file__).resolve().parent.parent


# ── 1. Canonical cache_mode_for & cache_state ────────────────────────────────

def test_cache_mode_for_gemini_4_is_implicit():
    info = prompt_anatomy.cache_mode_for(provider="gemini", model="gemini-4-neon", ttl="1h")
    assert info["mode"] == "implicit"
    assert info["ttl_seconds"] is None
    assert info["writes_reported"] is False
    assert "implicit" in info["label"].lower()


def test_cache_mode_for_fallback_infers_from_active_model():
    info = prompt_anatomy.cache_mode_for(provider="fallback", model="gemini-4-neon", ttl="1h")
    assert info["mode"] == "implicit"
    assert info["ttl_seconds"] is None
    assert info["writes_reported"] is False


def test_cache_mode_for_openai_is_implicit():
    info = prompt_anatomy.cache_mode_for(provider="openai", model="gpt-5.6-sol", ttl="1h")
    assert info["mode"] == "implicit"
    assert info["ttl_seconds"] is None
    assert info["writes_reported"] is False


def test_cache_mode_for_anthropic_is_explicit_with_ttl():
    info_1h = prompt_anatomy.cache_mode_for(provider="anthropic", model="claude-opus-5-5", ttl="1h")
    assert info_1h["mode"] == "explicit"
    assert info_1h["ttl_seconds"] == 3600
    assert info_1h["writes_reported"] is True

    info_5m = prompt_anatomy.cache_mode_for(provider="anthropic", model="claude-opus-5-5", ttl="5m")
    assert info_5m["mode"] == "explicit"
    assert info_5m["ttl_seconds"] == 300


def test_cache_mode_for_bedrock_and_local_is_none():
    b = prompt_anatomy.cache_mode_for(provider="bedrock", model="amazon.nova-2-lite-v1:0")
    assert b["mode"] == "none"
    assert b["ttl_seconds"] is None
    assert b["writes_reported"] is False

    loc = prompt_anatomy.cache_mode_for(provider="ollama", model="llama3:8b")
    assert loc["mode"] == "none"
    assert loc["writes_reported"] is False


def test_cache_state_implicit_has_no_fake_ttl_countdown():
    last = {
        "ts": "2026-11-21T10:00:00+00:00",
        "model": "gemini-4-neon",
        "usage": {"cache_read": 48000, "cache_write": 0, "input_tokens": 2000},
    }
    st = prompt_anatomy.cache_state(
        last, ttl="1h", now=1795255260.0,
        prefix_now="aaaa", prefix_sent="aaaa",
        provider="fallback", model="gemini-4-neon",
    )
    assert st["mode"] == "implicit"
    assert st["ttl_seconds"] is None
    assert st["warm_until"] is None
    assert st["writes_reported"] is False
    assert st["warm"] is True


# ── 2. Both /api/prompt/anatomy and /api/usage emit matching cache descriptor ─

def _make_gemini4_agent(memory):
    agent = MagicMock()
    agent.memory = memory
    agent.model = "gemini-4-neon"
    agent.provider_name = "fallback"
    agent.provider = MagicMock()
    agent.provider.name = "fallback"
    agent.provider._rungs = []
    agent.provider.active_label = "gemini"
    agent.provider._active = 0
    agent.context_window = 1048576
    agent.history_token_budget = 150000
    agent.history_max_messages = 100
    agent.tools = []
    agent._current_tools.return_value = []
    agent._running_turns = set()
    agent.last_usage = {"input": 2000, "cache_read": 50000, "cache_write": 0, "output": 400}
    agent.usage_totals = {"calls": 5, "hit_calls": 4, "input": 10000, "cache_read": 200000, "cache_write": 0, "output": 2000}
    return agent


def test_prompt_anatomy_route_emits_implicit_cache_mode_for_gemini_4():
    _root, memory, _client = make_tower()
    from tower.app import create_tower
    agent = _make_gemini4_agent(memory)
    c = create_tower(agent=agent, scheduler=None).test_client()
    anatomy = c.get("/api/prompt/anatomy").get_json()
    assert anatomy["cache"]["mode"] == "implicit"
    assert anatomy["cache"]["writes_reported"] is False
    assert anatomy["cache"]["ttl_seconds"] is None
    assert "implicit" in anatomy["cache"]["label"].lower()


def test_usage_route_emits_canonical_cache_mode_for_gemini_4():
    _root, memory, _client = make_tower()
    from tower.app import create_tower
    agent = _make_gemini4_agent(memory)
    c = create_tower(agent=agent, scheduler=None).test_client()
    usage = c.get("/api/usage").get_json()
    assert "cache" in usage
    assert usage["cache"]["mode"] == "implicit"
    assert usage["cache"]["writes_reported"] is False
    assert usage["cache"]["ttl_seconds"] is None
    assert "implicit" in usage["cache"]["label"].lower()


def test_model_catalogue_fills_automatic_caching_for_gemini_4(monkeypatch):
    import io
    import json
    _root, memory, _client = make_tower()
    catalogue = {
        "models": [
            {"id": "gemini-4-neon", "provider": "gemini", "context_window": 1048576, "caching": None},
            {"id": "claude-opus-5-5", "provider": "anthropic", "context_window": 200000, "caching": None},
            {"id": "amazon.nova-pro-v1:0", "provider": "bedrock", "context_window": 300000, "caching": "none"},
        ]
    }
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: io.BytesIO(json.dumps(catalogue).encode()))
    from tower.app import create_tower
    agent = _make_gemini4_agent(memory)
    c = create_tower(agent=agent, scheduler=None).test_client()
    data = c.get("/api/model").get_json()
    by_id = {m["id"]: m for m in data["models"]}
    assert by_id["gemini-4-neon"]["caching"] == "automatic"
    assert by_id["claude-opus-5-5"]["caching"] == "explicit"
    assert by_id["amazon.nova-pro-v1:0"]["caching"] == "none"


def test_anatomy_and_usage_emit_identical_cache_mode_for_gemini_4():
    _root, memory, _client = make_tower()
    from tower.app import create_tower
    agent = _make_gemini4_agent(memory)

    c = create_tower(agent=agent, scheduler=None).test_client()
    anatomy = c.get("/api/prompt/anatomy").get_json()
    usage = c.get("/api/usage").get_json()

    assert anatomy["cache"]["mode"] == "implicit"
    assert anatomy["cache"]["writes_reported"] is False
    assert anatomy["cache"]["ttl_seconds"] is None

    assert "cache" in usage
    assert usage["cache"]["mode"] == "implicit"
    assert usage["cache"]["writes_reported"] is False
    assert usage["cache"]["ttl_seconds"] is None
    assert usage["cache"]["label"] == anatomy["cache"]["label"]


# ── 3. Prompt Studio frontend (signal-prompt.js) livery-safe colors & copy ───

def test_signal_prompt_js_uses_livery_safe_green_and_implicit_copy():
    js = (ROOT / "tower" / "static" / "signal-prompt.js").read_text(encoding="utf-8")
    # Must NOT color Read from cache with var(--amber), which turns violet on purple liveries
    assert '["Read from cache", u.cache_read, "var(--amber)"]' not in js
    assert '[h.read, "var(--amber)"]' not in js
    # Must use a dedicated semantic green for Read from cache
    assert "#6ec98f" in js
    # Must render an explicit inline legend for the history chart
    assert "pmHistLegend" in js
    # Must handle implicit caching mode in both chart caption and cache window line
    assert 'mode === "implicit"' in js or "mode==='implicit'" in js or '=== "implicit"' in js


# ── 4. Converse right pop-in panel (chat.html + chat-cache-panel.js seam) ───

def test_chat_html_cache_panel_uses_usage_cache_mode_and_refreshes_on_unfold():
    html = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    seam = ROOT / "tower" / "static" / "chat-cache-panel.js"
    # Dedicated cache mode metric row in the right pop-in panel
    assert 'id="mCacheMode"' in html
    # chat.html stays below its 4550-line seam ceiling and loads the extracted JS
    assert len(html.splitlines()) <= 4550
    assert '/static/chat-cache-panel.js' in html
    assert seam.is_file(), "Expected extracted static seam tower/static/chat-cache-panel.js"
    js = seam.read_text(encoding="utf-8")
    assert "AeCachePanel" in js
    # Consumes u.cache from /api/usage
    assert "u.cache" in js
    # Unfolding the panel refreshes usage immediately (in seam or chat.html)
    combined = html + "\n" + js
    assert "if(!f) pollUsage()" in combined or "if (!f) pollUsage()" in combined or "!f && pollUsage()" in combined or "pollUsage()" in js
