"""Context windows must be provider-aware (2026-09-06).

A Gemini brain used to fall through to the 200k default -> a false
"128% of context" alarm and a premature history trim on a 1M-token model.
"""
import os
import importlib

import harness.agent as agent


def test_gemini_static_floor_is_one_million(monkeypatch):
    monkeypatch.delenv("AGENT_CONTEXT_WINDOW", raising=False)
    monkeypatch.setattr(agent, "_DISCOVERED_CONTEXT_WINDOWS", {})
    assert agent._resolve_context_window("gemini-3.8-flash") >= 1_000_000
    assert agent._resolve_context_window("GEMINI-2.5-PRO") >= 1_000_000


def test_discovered_beats_static(monkeypatch):
    monkeypatch.delenv("AGENT_CONTEXT_WINDOW", raising=False)
    monkeypatch.setattr(agent, "_DISCOVERED_CONTEXT_WINDOWS", {"gemini-3.8-flash": 42})
    assert agent._resolve_context_window("gemini-3.8-flash") == 42


def test_discovery_swallows_every_failure(monkeypatch):
    """No key, unreachable Aedelsten: discovery must not raise and must mark done."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("AEDELSTEN_URL", "http://127.0.0.1:9/v1")  # SPEC_aedelsten §1
    monkeypatch.setattr(agent, "_DISCOVERED_CONTEXT_WINDOWS", {})
    monkeypatch.setattr(agent, "_DISCOVERY_DONE", False)
    agent._run_model_discovery("")
    assert agent._DISCOVERY_DONE is True
    assert agent._resolve_context_window("gemini-3.8-flash") >= 1_000_000
