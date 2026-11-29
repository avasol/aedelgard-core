"""Nine Invariants Wave 3 — Agent FallbackProvider Anthropic cache TTL test (D5).

Covers:
  D5c: When Agent.provider is a FallbackProvider whose active rung is Anthropic
       (provider.name == "fallback", provider.active_provider_name == "anthropic"),
       _respond_inner must still apply cache_ttl.apply(...) for Anthropic 1h TTL.
"""
from __future__ import annotations

import ast
from pathlib import Path


def test_d5_agent_unwraps_fallback_provider_for_anthropic_cache_ttl():
    """agent.py must check active_provider_name (unwrapping FallbackProvider)
    before deciding whether to apply Anthropic cache_ttl."""
    src = (Path(__file__).resolve().parents[1] / "harness" / "agent.py").read_text(encoding="utf-8")
    # Locate the cache_ttl.apply call site and verify active_provider_name is consulted
    idx = src.find("cache_ttl.apply(")
    assert idx != -1, "cache_ttl.apply call site not found in harness/agent.py"
    window = src[max(0, idx - 350):idx + 120]
    assert "active_provider_name" in window, (
        "harness/agent.py checks provider.name == 'anthropic' directly without "
        "unwrapping FallbackProvider via active_provider_name"
    )
    # Also ensure the file parses cleanly
    ast.parse(src)
