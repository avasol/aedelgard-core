"""Acceptance tests for 1.28.7-mind:
1. Aedelsten-driven provider & model timeout metadata (harness/provider_table.py)
   consumed by harness/providers.py and harness/drone_room.py (no hardcoded 120s).
2. Transient transport retry in OpenAIProvider and GeminiProvider.
3. run_shell 600s default timeout + per-call timeout parameter + Windows Job Object
   containment helper in harness/tools.py (and 300s default in ext_runtime.py).
4. SSE stream resilience in tower/app.py & tower/templates/chat.html:
   mid-turn EventSource disconnect preserves the turn in _turns so reconnects
   succeed, and chat.html probes /api/chat/active + /api/history before showing
   'stream interrupted'.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
import pytest

from harness import drone_room as dr
from harness import ext_runtime
from harness import provider_table as pt
from harness import providers as P
from harness import tools


# ── 1. Aedelsten-governed provider & model timeouts ────────────────────────

def test_provider_table_timeout_for_defaults_and_aedelsten_override(tmp_path, monkeypatch):
    """provider_table.timeout_for(slot, model, dotenv_path) must return provider-
    specific timeout policy (>= 600s read for thinking providers anthropic/gemini/openai,
    >= 300s drone_read_s, connect_s=10.0) and honour Aedelsten /v1/providers and
    /v1/models catalogue overrides."""
    dotenv = tmp_path / ".env"
    dotenv.write_text("", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_DOTENV", str(dotenv))

    anth = pt.timeout_for("anthropic", dotenv_path=dotenv)
    gem = pt.timeout_for("gemini", dotenv_path=dotenv)
    oai = pt.timeout_for("openai", dotenv_path=dotenv)
    neb = pt.timeout_for("nebius", dotenv_path=dotenv)

    assert anth["read_s"] >= 600.0
    assert gem["read_s"] >= 600.0
    assert oai["read_s"] >= 600.0
    assert neb["read_s"] >= 360.0
    assert anth["drone_read_s"] >= 300.0
    assert neb["drone_read_s"] >= 300.0
    assert anth["connect_s"] == 10.0

    # Aedelsten /v1/providers cache override
    providers_cache = tmp_path / "aedelsten-providers.json"
    providers_cache.write_text(json.dumps({
        "providers": [
            {
                "id": "nebius",
                "slot": "nebius",
                "display_name": "Nebius",
                "dialect": "openai",
                "base_url": "https://api.studio.nebius.ai/v1",
                "auth": "api_key",
                "key_prefix": [],
                "connectable": True,
                "models_active": 12,
                "timeout": {
                    "read_s": 480.0,
                    "connect_s": 12.0,
                    "drone_read_s": 360.0,
                    "max_retries": 3,
                },
            }
        ]
    }), encoding="utf-8")
    neb_overridden = pt.timeout_for("nebius", dotenv_path=dotenv)
    assert neb_overridden["read_s"] == 480.0
    assert neb_overridden["connect_s"] == 12.0
    assert neb_overridden["drone_read_s"] == 360.0
    assert neb_overridden["max_retries"] == 3

    # Aedelsten /v1/models catalogue: a reasoning/thinking model on a fast provider
    # automatically bumps read_s to at least 600.0s.
    cat_cache = tmp_path / "aedelsten-catalogue.json"
    cat_cache.write_text(json.dumps({
        "models": [
            {
                "id": "deepseek-ai/DeepSeek-R1",
                "provider": "nebius",
                "status": "active",
                "tier": "reasoning",
                "features": ["tool_use", "thinking"],
            }
        ]
    }), encoding="utf-8")
    neb_reasoning = pt.timeout_for("nebius", model="deepseek-ai/DeepSeek-R1", dotenv_path=dotenv)
    assert neb_reasoning["read_s"] >= 600.0


def test_providers_and_drone_room_have_no_120s_timeout(monkeypatch):
    """Neither providers.py nor drone_room.openai_chat may default to 120s."""
    monkeypatch.delenv("AGENT_HTTP_READ_TIMEOUT", raising=False)
    monkeypatch.delenv("GEMINI_HTTP_READ_TIMEOUT", raising=False)

    assert P._DEFAULT_READ_TIMEOUT >= 600.0
    ct = P._client_timeout("anthropic")
    assert ct.read >= 600.0

    # drone_room.openai_chat default timeout must be >= 300s (not 120s)
    import inspect
    sig = inspect.signature(dr.openai_chat)
    default_t = sig.parameters["timeout"].default
    assert default_t is None or default_t >= 300


def test_openai_and_gemini_retry_once_on_transient_read_timeout(monkeypatch):
    """If an outbound provider request hits a transient httpx.ReadTimeout (e.g. a
    120s corporate NAT idle reset), OpenAIProvider and GeminiProvider must retry
    automatically and succeed when the second attempt answers 200."""
    attempts = {"oai": 0, "gem": 0}

    def oai_handler(request):
        attempts["oai"] += 1
        if attempts["oai"] == 1:
            raise httpx.ReadTimeout("simulated 120s NAT idle timeout")
        return httpx.Response(200, json={
            "id": "chatcmpl-1",
            "model": "gpt-4o-mini",
            "choices": [{"message": {"role": "assistant", "content": "recovered"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2},
        })

    prov = P.OpenAIProvider(api_key="sk-test", model="gpt-4o-mini")
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(oai_handler))
    resp = asyncio.run(prov.complete(
        model="gpt-4o-mini",
        max_tokens=64,
        system=[{"type": "text", "text": "sys"}],
        tools=[],
        messages=[{"role": "user", "content": "hello"}],
    ))
    assert attempts["oai"] == 2
    assert resp.content[0].text == "recovered"

    def gem_handler(request):
        attempts["gem"] += 1
        if attempts["gem"] == 1:
            raise httpx.ReadTimeout("simulated 120s NAT idle timeout")
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": "gem-recovered"}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 2},
        })

    gem = P.GeminiProvider(api_key="AIza-test", model="gemini-3.1-pro")
    gem._client = httpx.AsyncClient(transport=httpx.MockTransport(gem_handler))
    g_resp = asyncio.run(gem.complete(
        model="gemini-3.1-pro",
        max_tokens=64,
        system=[{"type": "text", "text": "sys"}],
        tools=[],
        messages=[{"role": "user", "content": "hello"}],
    ))
    assert attempts["gem"] == 2
    assert g_resp.content[0].text == "gem-recovered"


def test_drone_openai_chat_retries_transient_timeout():
    """drone_room.openai_chat must retry once on a transient httpx.ReadTimeout
    before raising DroneProviderError."""
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ReadTimeout("transient read timeout")
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1},
        })

    chat = dr.openai_chat("https://p.example/v1", "K", "m", transport=httpx.MockTransport(handler))
    res = chat([{"role": "user", "content": "hi"}], dr.TOOLS)
    assert calls["n"] == 2
    assert res["message"]["content"] == "ok"


# ── 2. run_shell 600s default + per-call timeout + Win32 Job Object ────────

def test_shell_timeout_default_is_600_and_supports_per_call_override(monkeypatch):
    """_shell_timeout() must default to 600s (not 120s), respect AEDELGARD_SHELL_TIMEOUT,
    and accept a per-call override clamped to [5, 3600]."""
    monkeypatch.delenv("AEDELGARD_SHELL_TIMEOUT", raising=False)
    assert tools._shell_timeout() == 600
    assert tools._shell_timeout(900) == 900
    assert tools._shell_timeout(1) == 5
    assert tools._shell_timeout(99999) == 3600

    # run_shell tool schema must advertise optional 'timeout'
    run_shell_schema = next(t for t in tools.TOOL_DEFINITIONS if t["name"] == "run_shell")
    props = run_shell_schema["input_schema"]["properties"]
    assert "timeout" in props
    assert props["timeout"]["type"] == "integer"

    # execute_tool('run_shell', ...) must forward timeout to _run_shell
    out = asyncio.run(tools.execute_tool("run_shell", {"command": "echo ok-timeout", "timeout": 15}))
    assert out == "ok-timeout"

    # _TIMEOUT_MSG must preserve 'process tree' and 'FILE' (for test_reins.py) AND mention timeout parameter
    assert "process tree" in tools._TIMEOUT_MSG
    assert "FILE" in tools._TIMEOUT_MSG
    assert "timeout" in tools._TIMEOUT_MSG.lower()

    # ext_runtime default tool_timeout must be >= 300s
    rt = ext_runtime.ExtensionRuntime()
    assert rt._tool_timeout >= 300.0


def test_windows_job_object_containment_helper_exists():
    """harness/tools.py must define _WindowsJobGuard (or equivalent Job Object
    containment helper) used by _run_shell_blocking_windows so detached child
    processes on Windows are terminated when run_shell exits or times out."""
    assert hasattr(tools, "_WindowsJobGuard"), (
        "Expected _WindowsJobGuard in harness/tools.py for Win32 Job Object containment"
    )
    # On non-Windows, _WindowsJobGuard must be a safe no-op context manager.
    with tools._WindowsJobGuard() as guard:
        assert guard is not None


# ── 3. SSE stream reconnect & history recovery in Tower + chat.html ────────

def test_chat_html_reconnects_sse_and_recovers_from_history():
    """tower/templates/chat.html must not immediately abort with 'stream interrupted'
    on the first EventSource error; it must check /api/chat/active to reconnect
    or recover the completed turn from /api/history."""
    chat_html = (Path(__file__).resolve().parent.parent / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert "/api/chat/active" in chat_html
    # Verify there is an SSE error recovery / reconnect handler around es.onerror
    assert "sseReconnect" in chat_html or "recoverOrReconnectStream" in chat_html, (
        "Expected chat.html to implement sseReconnect / recoverOrReconnectStream on es.onerror"
    )


def test_run_shell_sets_active_shell_timeout_env_and_spawn_audit_logs_it(monkeypatch):
    """_run_shell / _run_shell_blocking_windows must expose the effective timeout
    to subprocess.Popen env as AEDELGARD_ACTIVE_SHELL_TIMEOUT, and body_launch's
    SPAWN-AUDIT hook must include `(timeout=<N>s)` when present."""
    import logging
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packaging" / "common"))
    import body_launch

    tools_src = (Path(__file__).resolve().parent.parent / "harness" / "tools.py").read_text(encoding="utf-8")
    assert "AEDELGARD_ACTIVE_SHELL_TIMEOUT" in tools_src

    bl_src = (Path(__file__).resolve().parent.parent / "packaging" / "common" / "body_launch.py").read_text(encoding="utf-8")
    assert "AEDELGARD_ACTIVE_SHELL_TIMEOUT" in bl_src
    assert "SPAWN-AUDIT (timeout=" in bl_src

    out = asyncio.run(tools._run_shell("echo $AEDELGARD_ACTIVE_SHELL_TIMEOUT", timeout=42))
    assert "42" in out
