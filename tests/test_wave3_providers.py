"""Nine Invariants Wave 3 — Providers reliability & credential separation tests (D5, D8).

Covers:
  D5a: FallbackProvider resets _demoted_at when a primary re-probe fails and
       falls back to the already-active secondary rung (avoiding re-probing
       the dead primary on every single subsequent call).
  D5b: FallbackProvider exposes active_provider_name reflecting the underlying
       active rung's provider name (e.g. 'anthropic', 'gemini').
  D8:  LocalProvider must NEVER fall back to OPENAI_API_KEY from os.environ.
"""
from __future__ import annotations

import asyncio


class _DummyProvider:
    def __init__(self, name: str, fail: bool = False):
        self.name = name
        self.fail = fail
        self.calls = 0

    async def complete(self, **kwargs):
        self.calls += 1
        if self.fail:
            raise ConnectionError("HTTP 503 Service Unavailable")
        return {"ok": True, "provider": self.name}

    def usage(self, raw):
        return None


class _DummyRung:
    def __init__(self, label: str, provider, model: str = "m"):
        self.label = label
        self.provider = provider
        self.model = model
        self.provider_name = provider.name

    def get(self):
        return self.provider


def test_d5_fallback_provider_resets_demoted_at_on_failed_primary_reprobe(monkeypatch):
    """After retry_primary_s elapses, if primary re-probe fails and falls back
    to the already-active secondary rung, _demoted_at must be reset so the next
    call does NOT immediately re-probe the dead primary again."""
    from harness import providers as prov_mod

    clock = {"t": 1000.0}
    monkeypatch.setattr(prov_mod.time, "monotonic", lambda: clock["t"])

    primary = _DummyProvider("anthropic", fail=True)
    secondary = _DummyProvider("gemini", fail=False)
    fb = prov_mod.FallbackProvider(
        [_DummyRung("anthropic:primary", primary), _DummyRung("gemini:backup", secondary)],
        retry_primary_s=60.0,
    )

    async def _call():
        return await fb.complete(
            model="m", max_tokens=100, system=[], tools=[], messages=[]
        )

    # Call 1 at t=1000: primary fails -> demotes to secondary (_demoted_at=1000)
    asyncio.run(_call())
    assert primary.calls == 1
    assert secondary.calls == 1

    # Call 2 at t=1065 (>= 60s): probe window elapsed -> re-probes primary (fails),
    # falls back to secondary. _demoted_at MUST be reset to 1065!
    clock["t"] = 1065.0
    asyncio.run(_call())
    assert primary.calls == 2
    assert secondary.calls == 2

    # Call 3 at t=1070 (only 5s later): must NOT re-probe primary again!
    clock["t"] = 1070.0
    asyncio.run(_call())
    assert primary.calls == 2, f"primary was re-probed immediately after failed probe ({primary.calls} calls)"
    assert secondary.calls == 3


def test_d5_fallback_provider_exposes_active_provider_name():
    """FallbackProvider.active_provider_name must unwrap the underlying active
    rung's provider name so callers (like Anthropic 1h cache TTL) see 'anthropic'."""
    from harness.providers import FallbackProvider

    primary = _DummyProvider("anthropic", fail=False)
    secondary = _DummyProvider("gemini", fail=False)
    fb = FallbackProvider(
        [_DummyRung("anthropic:primary", primary), _DummyRung("gemini:backup", secondary)]
    )

    assert fb.active_provider_name == "anthropic"
    fb._active = 1
    assert fb.active_provider_name == "gemini"


def test_d8_local_provider_never_reads_openai_api_key(monkeypatch):
    """LocalProvider must NEVER fall back to OPENAI_API_KEY as its bearer token
    (Invariant 6: One Secret, One Purpose)."""
    from harness.providers import LocalProvider

    monkeypatch.setenv("OPENAI_API_KEY", "sk-cloud-secret-must-never-leak-to-local")
    monkeypatch.delenv("LOCAL_API_KEY", raising=False)

    lp = LocalProvider(model="llama3")
    assert lp.api_key == "local"
    assert lp.api_key != "sk-cloud-secret-must-never-leak-to-local"
