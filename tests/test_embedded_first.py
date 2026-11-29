"""THE EMBEDDED-FIRST DOCTRINE (2026-08-29) — "If we have an Aedelgard key,
we first attempt to summon the 'embedded' in the key provider - if there is
one. Otherwise we fall back on the models and /keys added to the Aedelgard
keyring." (Design invariant.)

AGENT_PROVIDER, by the time any of this runs, is already the FINAL resolved
choice (post THE AEDELGARD SAFETY NET + keyring.active_brain()'s decline-by-
default doctrine, sealed 2026-08-03). These tests guard three things that
must all move together:

1. _aedelsten_provider_scope() maps AGENT_PROVIDER to the right Palantír
   vendor — "aedelgard" (the broker) to "anthropic" (the one vendor the
   broker actually executes, per hq/relay.py), a direct vendor to itself.
2. _get_supreme_model() honours that scope instead of hardcoding anthropic.
3. call_planner() actually EXECUTES on the scoped vendor via the provider
   seam when it isn't anthropic — recommending a model on a vendor you then
   never call would be worse than the old hardcode.
4. The Agent's own default model (self.model, when unset) asks Palantír
   for a live Anthropic recommendation only when the scope is anthropic;
   non-Anthropic providers are untouched (they resolve their own model).
"""
import json
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import harness.agent as agent_mod  # noqa: E402


class _FakeResp:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode()

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _reset_cache():
    agent_mod._aedelsten_cache = None
    agent_mod._aedelsten_cache_at = 0.0


# ── scope mapping ─────────────────────────────────────────────────────────

def test_scope_aedelgard_maps_to_anthropic(monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER", "aedelgard")
    assert agent_mod._aedelsten_provider_scope() == "anthropic"


def test_scope_unset_defaults_to_anthropic(monkeypatch):
    monkeypatch.delenv("AGENT_PROVIDER", raising=False)
    assert agent_mod._aedelsten_provider_scope() == "anthropic"


def test_scope_direct_vendor_passes_through(monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER", "openai")
    assert agent_mod._aedelsten_provider_scope() == "openai"


def test_scope_google_alias_maps_to_gemini(monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER", "google")
    assert agent_mod._aedelsten_provider_scope() == "gemini"


def test_scope_custom_alias_maps_to_openai(monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER", "custom")
    assert agent_mod._aedelsten_provider_scope() == "openai"


# ── _get_supreme_model scoping ────────────────────────────────────────────

def test_supreme_queries_palantir_scoped_to_active_provider(monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER", "openai")
    _reset_cache()
    payload = {"ranked": [{"model_id": "gpt-5.6-sol", "score": 9.1}]}
    with patch("urllib.request.urlopen", return_value=_FakeResp(payload)) as mock_open:
        best = agent_mod._get_supreme_model()
    assert best == "gpt-5.6-sol"
    called_url = mock_open.call_args[0][0]
    assert "providers=openai" in called_url


def test_supreme_falls_back_to_heuristic_when_palantir_empty(monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER", "aedelgard")
    _reset_cache()
    with patch("urllib.request.urlopen", side_effect=OSError("no net")):
        best = agent_mod._get_supreme_model()
    assert isinstance(best, str) and best  # heuristic/static fallback, never empty


# ── default model resolution (Agent construction) ────────────────────────

def test_resolve_default_anthropic_model_uses_palantir(monkeypatch):
    _reset_cache()
    payload = {"ranked": [{"model_id": "claude-sonnet-6", "score": 8.0}]}
    with patch("urllib.request.urlopen", return_value=_FakeResp(payload)):
        assert agent_mod._resolve_default_anthropic_model() == "claude-sonnet-6"


def test_resolve_default_anthropic_model_falls_back_on_outage(monkeypatch):
    _reset_cache()
    with patch("urllib.request.urlopen", side_effect=OSError("no net")):
        assert agent_mod._resolve_default_anthropic_model() == "claude-sonnet-5"


# ── call_planner execution path ──────────────────────────────────────────

class _FakeBlock:
    def __init__(self, text):
        self.type = "text"
        self.text = text


class _FakeUsage:
    def __init__(self, inp=10, out=5):
        self.input_tokens = inp
        self.output_tokens = out


class _FakeProviderResponse:
    def __init__(self, text):
        self.content = [_FakeBlock(text)]
        self.usage = _FakeUsage()


def test_call_planner_executes_on_non_anthropic_scope_via_seam(monkeypatch):
    """When the resolved scope is NOT anthropic, call_planner must actually
    run the turn through make_provider(scope).complete(...) — recommending
    a vendor and then silently calling Anthropic anyway would be the
    exact bug this doctrine closes."""
    import asyncio
    monkeypatch.setenv("AGENT_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key")
    _reset_cache()

    recommend_payload = {"ranked": [{"model_id": "gpt-5.6-sol", "score": 9.0}]}
    fake_provider = MagicMock()
    fake_provider.complete = AsyncMock(
        return_value=_FakeProviderResponse("## GOAL\nDo the thing."))

    with patch("urllib.request.urlopen", return_value=_FakeResp(recommend_payload)), \
         patch("harness.providers.make_provider", return_value=fake_provider) as mock_make:
        plan_text, model_used = asyncio.run(
            agent_mod.call_planner("do the thing", api_key="unused-for-this-scope")
        )

    mock_make.assert_called_once_with("openai")
    fake_provider.complete.assert_awaited_once()
    assert model_used == "gpt-5.6-sol"
    assert "Do the thing" in plan_text


def test_call_planner_stays_on_direct_anthropic_sdk_when_scope_is_anthropic(monkeypatch):
    """Byte-identical to the pre-existing behaviour — zero regression."""
    import asyncio
    monkeypatch.setenv("AGENT_PROVIDER", "aedelgard")
    _reset_cache()

    recommend_payload = {"ranked": [{"model_id": "claude-opus-5", "score": 9.9}]}

    fake_message = MagicMock()
    fake_message.content = [MagicMock(text="## GOAL\nPlan it.")]
    fake_message.usage = _FakeUsage()
    fake_client = MagicMock()
    fake_client.messages.create.return_value = fake_message

    with patch("urllib.request.urlopen", return_value=_FakeResp(recommend_payload)), \
         patch("anthropic.Anthropic", return_value=fake_client), \
         patch("harness.providers.make_provider") as mock_make:
        plan_text, model_used = asyncio.run(
            agent_mod.call_planner("plan it", api_key="sk-ant-test")
        )

    mock_make.assert_not_called()
    assert model_used == "claude-opus-5"
    assert "Plan it" in plan_text
