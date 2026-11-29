"""Switching away from a retired provider and skipping failed keys in fallbacks.

Regression suite for two upgrade-path defects:
1. A body booting on the retired ``aedelgard`` relay must still allow the
   operator to switch AWAY to any valid, keyed provider via POST /api/model
   (while still refusing unkeyed targets or targeting ``aedelgard`` itself).
2. ``fallback_ladder.derive()`` must skip any slot whose recorded
   ``key_health`` status is ``"failed"``, so a defunct credential cannot be
   silently armed behind the newly selected brain.
"""
import io
import json
import os
from types import SimpleNamespace

import pytest

from harness import fallback_ladder, key_health
from harness import local_keyring as lk
from tower.app import create_tower


def _make_tower(monkeypatch, tmp_path, *, ring, current_provider="aedelgard",
                current_model="claude-old"):
    monkeypatch.setattr(os, "environ", dict(os.environ))
    catalogue = {"models": [
        {"id": "nebius-fixture", "provider": "nebius", "context_window": 128000},
        {"id": "anthropic-fixture", "provider": "anthropic", "context_window": 200000},
        {"id": "gemini-fixture", "provider": "gemini", "context_window": 1000000},
    ]}
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *a, **kw: io.BytesIO(json.dumps(catalogue).encode()),
    )
    dotenv = tmp_path / ".env"
    monkeypatch.setenv("AEDELGARD_DOTENV", str(dotenv))
    monkeypatch.setenv("AGENT_PROVIDER", current_provider)
    monkeypatch.delenv("AGENT_MODEL_FALLBACKS", raising=False)
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("NEBIUS_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    lk.save(dotenv, ring)
    monkeypatch.setattr(
        "harness.providers.make_provider",
        lambda vendor: SimpleNamespace(name=vendor),
    )
    agent = SimpleNamespace(
        model=current_model,
        provider=SimpleNamespace(name=current_provider),
        context_window=200000,
        history_token_budget=140000,
    )
    app = create_tower(agent=agent, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), agent, dotenv


# ── 1. Switching away from retired provider ────────────────────────────

def test_switch_away_from_retired_provider_to_keyed_nebius_succeeds(monkeypatch, tmp_path):
    ring = {"nebius": {"key": "nb-valid-test-key"}}
    client, agent, dotenv = _make_tower(
        monkeypatch, tmp_path, ring=ring, current_provider="aedelgard"
    )
    rows = client.get("/api/model").json["models"]
    nb = next(m for m in rows if m["id"] == "nebius-fixture")
    assert nb["key_present"] is True
    assert nb["selectable"] is True

    resp = client.post(
        "/api/model", json={"id": "nebius-fixture", "provider": "nebius"}
    )
    assert resp.status_code == 200, resp.json
    assert resp.json["ok"] is True
    assert resp.json["provider"] == "nebius"
    assert resp.json["current"] == "nebius-fixture"
    assert agent.provider.name == "nebius"
    assert agent.model == "nebius-fixture"
    saved = lk.load(dotenv)
    assert saved["_active"] == "nebius"
    assert saved["nebius"]["model"] == "nebius-fixture"


def test_switch_away_from_retired_provider_without_target_key_still_refuses(
    monkeypatch, tmp_path
):
    ring = {"nebius": {"key": "nb-valid-test-key"}}
    client, agent, _dotenv = _make_tower(
        monkeypatch, tmp_path, ring=ring, current_provider="aedelgard"
    )
    resp = client.post(
        "/api/model", json={"id": "anthropic-fixture", "provider": "anthropic"}
    )
    assert resp.status_code == 409
    assert resp.json["ok"] is False
    assert agent.provider.name == "aedelgard"


# ── 2. Skipping failed keys in fallback_ladder.derive() ────────────────

def test_derive_skips_failed_slot_with_explicit_data_root(tmp_path):
    key_health.record(tmp_path, "anthropic", "failed", "HTTP 401 rejected")
    key_health.record(tmp_path, "gemini", "ok", "")
    ring = {
        "nebius": {"key": "nb-k", "model": "nebius-fixture"},
        "anthropic": {"key": "ant-dead", "model": "claude-old"},
        "gemini": {"key": "gem-k", "model": "gemini-fixture"},
    }
    chain = fallback_ladder.derive(ring, "nebius", data_root=tmp_path)
    assert "anthropic:" not in chain
    assert chain == "gemini:gemini-fixture"


def test_derive_skips_failed_slot_via_aedelgard_dotenv_env(monkeypatch, tmp_path):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    key_health.record(tmp_path, "anthropic", "failed", "HTTP 401 rejected")
    ring = {
        "nebius": {"key": "nb-k", "model": "nebius-fixture"},
        "anthropic": {"key": "ant-dead", "model": "claude-old"},
    }
    assert fallback_ladder.derive(ring, "nebius") == ""


def test_derive_keeps_untested_and_unreachable_slots(monkeypatch, tmp_path):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    key_health.record(tmp_path, "anthropic", "failed", "HTTP 401 rejected")
    key_health.record(tmp_path, "gemini", "unreachable", "timeout")
    # openai is never recorded (status None -> untested)
    ring = {
        "nebius": {"key": "nb-k", "model": "nebius-fixture"},
        "anthropic": {"key": "ant-dead", "model": "claude-old"},
        "gemini": {"key": "gem-k", "model": "gemini-fixture"},
        "openai": {"key": "oai-k", "model": "gpt-fixture"},
    }
    chain = fallback_ladder.derive(ring, "nebius")
    assert "anthropic:" not in chain
    assert "gemini:gemini-fixture" in chain
    assert "openai:gpt-fixture" in chain


def test_derive_handles_corrupt_key_health_file_gracefully(monkeypatch, tmp_path):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    (tmp_path / "key_health.json").write_text("{not valid json", encoding="utf-8")
    ring = {
        "nebius": {"key": "nb-k", "model": "nebius-fixture"},
        "gemini": {"key": "gem-k", "model": "gemini-fixture"},
    }
    assert fallback_ladder.derive(ring, "nebius") == "gemini:gemini-fixture"


# ── 3. End-to-end: retired + defunct anthropic -> switch to nebius ─────

def test_switch_from_retired_to_nebius_excludes_failed_anthropic_fallback(
    monkeypatch, tmp_path
):
    key_health.record(tmp_path, "anthropic", "failed", "HTTP 401 rejected")
    ring = {
        "anthropic": {"key": "ant-dead", "model": "claude-old"},
        "nebius": {"key": "nb-valid-test-key"},
    }
    client, agent, dotenv = _make_tower(
        monkeypatch, tmp_path, ring=ring, current_provider="aedelgard"
    )
    resp = client.post(
        "/api/model", json={"id": "nebius-fixture", "provider": "nebius"}
    )
    assert resp.status_code == 200, resp.json
    assert agent.provider.name == "nebius"
    saved = lk.load(dotenv)
    assert saved["_active"] == "nebius"
    assert saved["_model_fallbacks"] == ""
