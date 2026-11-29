"""Acceptance tests for harness/compaction.py economy-tier Gemini 4 fallback (Wave 1).

Spec: docs/SPEC_sol62_gemini4_tier_routing.md §1 & §3.
Protected contract — worker drones may never edit this file.
"""
import urllib.request

from harness import compaction


def _block_network(monkeypatch):
    def _boom(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(urllib.request, "urlopen", _boom)


def test_gemini_static_economy_fallback_is_gemini4_hydrogen(monkeypatch):
    compaction._ECONOMY_MODEL_CACHE.clear()
    monkeypatch.delenv("AGENT_HEARTBEAT_MODEL", raising=False)
    _block_network(monkeypatch)
    assert compaction.get_economy_summary_model("gemini") == "gemini-4-hydrogen"
    compaction._ECONOMY_MODEL_CACHE.clear()
    assert compaction.get_economy_summary_model("google") == "gemini-4-hydrogen"


def test_offline_economy_fallback_honours_same_vendor_heartbeat_model(monkeypatch):
    compaction._ECONOMY_MODEL_CACHE.clear()
    monkeypatch.setenv("AGENT_HEARTBEAT_MODEL", "gemini-4-neon")
    _block_network(monkeypatch)
    assert compaction.get_economy_summary_model("gemini") == "gemini-4-neon"


def test_offline_economy_fallback_ignores_cross_vendor_heartbeat_model(monkeypatch):
    compaction._ECONOMY_MODEL_CACHE.clear()
    monkeypatch.setenv("AGENT_HEARTBEAT_MODEL", "gemini-4-hydrogen")
    _block_network(monkeypatch)
    chosen = compaction.get_economy_summary_model("anthropic")
    assert chosen.startswith("claude-")
