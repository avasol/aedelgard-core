"""ARMING THE LADDER (docs/SPEC_fallback_ladder_arming.md).

The ladder was built and tested, but nothing ever set AGENT_MODEL_FALLBACKS:
the ring slot was written as "" on every switch and never derived. So a dry key
still reached the operator as silence (2026-11-01, Gemini HTTP 402).

Under test:
1. derive() walks the provider table, skipping the primary, unattached slots
   and slots with no recorded model; capped by `limit`.
2. Body-only slots (local, custom) are never auto-derived.
3. Boot DERIVES when the ring has no `_model_fallbacks` key OR an empty one (the
   pre-fix fingerprint); a non-empty explicit chain is respected verbatim.
4. A model switch arms the ladder from the remaining attached brains, while a
   single-brain body keeps today's plain-provider parity.
"""
import io
import json
from types import SimpleNamespace

import pytest

from harness import fallback_ladder


# ── 1. derivation ──────────────────────────────────────────────────────

def _ring(**slots):
    return {name: rec for name, rec in slots.items()}


def test_derive_skips_primary_and_orders_by_the_table():
    ring = {
        "anthropic": {"key": "k", "model": "claude-fable-5-1"},
        "gemini": {"key": "k", "model": "gemini-3.1-pro-preview"},
        "openai": {"key": "k", "model": "gpt-6.1-terra"},
    }
    # Primary is openai; the table order (anthropic, gemini, …) is what remains.
    assert fallback_ladder.derive(ring, "openai") == (
        "anthropic:claude-fable-5-1,gemini:gemini-3.1-pro-preview")


def test_derive_respects_the_limit():
    ring = {
        "anthropic": {"key": "k", "model": "a-model"},
        "gemini": {"key": "k", "model": "g-model"},
        "openai": {"key": "k", "model": "o-model"},
        "mistral": {"key": "k", "model": "m-model"},
    }
    assert fallback_ladder.derive(ring, "openai", limit=1) == "anthropic:a-model"
    assert fallback_ladder.derive(ring, "openai", limit=2).count(",") == 1


def test_derive_skips_unattached_and_modelless_slots():
    ring = {
        "anthropic": {"key": "k"},                     # attached, no model
        "gemini": {"model": "gemini-3.1-pro-preview"},  # model, no key
        "openai": {"key": "k", "model": "gpt-6.1-terra"},
        "mistral": {"key": "k", "model": "mistral-large"},
    }
    assert fallback_ladder.derive(ring, "openai") == "mistral:mistral-large"


def test_body_only_slots_are_never_auto_derived():
    ring = {
        "local": {"model": "llama3.1", "base_url": "http://localhost:11434/v1"},
        "custom": {"key": "k", "model": "c-model"},
        "openai": {"key": "k", "model": "gpt-6.1-terra"},
    }
    assert fallback_ladder.derive(ring, "openai") == ""


def test_derive_with_nothing_else_attached_is_empty():
    ring = {"openai": {"key": "k", "model": "gpt-6.1-terra"}}
    assert fallback_ladder.derive(ring, "openai") == ""


def test_derive_never_raises_on_a_malformed_ring():
    assert fallback_ladder.derive(None, "openai") == ""
    assert fallback_ladder.derive({"openai": 7}, "openai") == ""
    assert fallback_ladder.derive({}, "") == ""


# ── 2/3. the boot seam ─────────────────────────────────────────────────

def _save_ring(tmp_path, ring):
    from harness import local_keyring as lk
    lk.save(tmp_path / ".env", ring)


def test_boot_derives_a_ladder_when_the_ring_has_no_key(tmp_path):
    from harness import local_keyring as lk
    _save_ring(tmp_path, {"_active": "openai",
                          "openai": {"key": "k", "model": "gpt-6.1-terra"},
                          "anthropic": {"key": "k", "model": "claude-fable-5-1"}})
    env = {}
    assert lk.hydrate_startup(tmp_path / ".env", env)
    assert env["AGENT_PROVIDER"] == "openai"
    assert env["AGENT_MODEL_FALLBACKS"] == "anthropic:claude-fable-5-1"


def test_boot_derives_over_a_stranded_empty_ladder(tmp_path):
    """`""` is the BUG's fingerprint, not a preference.

    `_switch_model` wrote `""` on every switch (commit 728b11a), so every ring
    that ever used the model picker carries a stranded `""` — including the
    wounded body (verified 2026-11-01: the live ring held `_model_fallbacks: ''`,
    written by that morning's own recovery switch). Honouring it verbatim would
    leave the ladder empty on exactly the body this fix exists for, so boot
    derives instead. `""` is unreachable as a deliberate user choice: nothing in
    the product can set it, and "no ladder" is expressed by having nothing else
    attached (which derives to `""` anyway).
    """
    from harness import local_keyring as lk
    _save_ring(tmp_path, {"_active": "openai", "_model_fallbacks": "",
                          "openai": {"key": "k", "model": "gpt-6.1-terra"},
                          "anthropic": {"key": "k", "model": "claude-fable-5-1"}})
    env = {}
    assert lk.hydrate_startup(tmp_path / ".env", env)
    assert env["AGENT_MODEL_FALLBACKS"] == "anthropic:claude-fable-5-1"


def test_boot_respects_an_explicit_chain(tmp_path):
    from harness import local_keyring as lk
    _save_ring(tmp_path, {"_active": "openai",
                          "_model_fallbacks": "mistral:mistral-large",
                          "openai": {"key": "k", "model": "gpt-6.1-terra"},
                          "anthropic": {"key": "k", "model": "claude-fable-5-1"},
                          "mistral": {"key": "k", "model": "mistral-large"}})
    env = {}
    assert lk.hydrate_startup(tmp_path / ".env", env)
    assert env["AGENT_MODEL_FALLBACKS"] == "mistral:mistral-large"


# ── 4. the switch seam ─────────────────────────────────────────────────

@pytest.fixture
def tower(monkeypatch, tmp_path):
    """A Tower whose ring holds two attached brains, as in the field case."""
    import os
    monkeypatch.setattr(os, "environ", dict(os.environ))
    catalogue = {'models': [
        {'id': 'primary-fixture', 'provider': 'local', 'context_window': 128000},
        {'id': 'second-fixture', 'provider': 'anthropic', 'context_window': 200000},
        {'id': 'third-fixture', 'provider': 'mistral', 'context_window': 128000}]}
    monkeypatch.setattr('urllib.request.urlopen',
                        lambda *a, **kw: io.BytesIO(json.dumps(catalogue).encode()))
    monkeypatch.setenv('AEDELGARD_DOTENV', str(tmp_path / '.env'))
    monkeypatch.setenv('AGENT_PROVIDER', 'local')
    monkeypatch.delenv('AGENT_MODEL_FALLBACKS', raising=False)
    from harness import local_keyring as lk
    lk.save(tmp_path / '.env', {
        '_active': 'local',
        'local': {'base_url': 'http://localhost:11434/v1', 'model': 'primary-fixture'},
        'anthropic': {'key': 'synthetic', 'model': 'second-fixture'},
        'mistral': {'key': 'synthetic', 'model': 'third-fixture'}})
    monkeypatch.setattr('harness.providers.make_provider',
                        lambda vendor: SimpleNamespace(name=vendor))
    agent = SimpleNamespace(model='primary-fixture',
                            provider=SimpleNamespace(name='local'),
                            context_window=128000, history_token_budget=100000)
    from tower.app import create_tower
    app = create_tower(agent=agent, scheduler=None)
    app.config['TESTING'] = True
    return app.test_client(), agent, tmp_path


def test_switch_arms_the_ladder_from_the_other_brains(tower):
    from harness import local_keyring as lk
    client, agent, tmp_path = tower
    response = client.post('/api/model', json={'id': 'second-fixture',
                                               'provider': 'anthropic'})
    assert response.json['ok'], response.json
    ring = lk.load(tmp_path / '.env')
    # Arming is visible: the remaining CLOUD brain becomes the rung ...
    assert 'mistral:third-fixture' in ring['_model_fallbacks']
    # ... and the body-only slot is never a rung (spec 2a): a ladder pointing at
    # a local server that may not be running is worse than no ladder, so `local`
    # stays out even though it is attached and carries a model.
    assert 'local:' not in ring['_model_fallbacks']


def test_switch_with_a_single_brain_keeps_plain_provider_parity(tower, monkeypatch):
    from harness import local_keyring as lk
    client, agent, tmp_path = tower
    # Detach every other brain: a lone attachment must derive to an empty chain,
    # which is exactly today's behaviour (make_provider returns the plain one).
    ring = lk.load(tmp_path / '.env')
    del ring['anthropic']
    del ring['mistral']
    lk.save(tmp_path / '.env', ring)
    response = client.post('/api/model', json={'id': 'primary-fixture',
                                               'provider': 'local'})
    assert response.json['ok'], response.json
    assert lk.load(tmp_path / '.env')['_model_fallbacks'] == ''
