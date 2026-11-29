"""Tests for the two-movement setup wizard:
1. Verify Aedelgard Key & Harness Consent
2. Palantir Model Intelligence & Brain Key Sealing
"""

import pytest
from unittest.mock import MagicMock, patch
import httpx
from tower.app import create_tower


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_verify_aedk_requires_key(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    r = c.post("/api/setup/verify-aedk", json={})
    assert r.status_code == 400
    assert "Paste your Aedelgard key" in r.get_json()["error"]


def test_verify_aedk_rejects_sk_provider_key(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    r = c.post("/api/setup/verify-aedk", json={"aedk": "sk-ant-test12345"})
    assert r.status_code == 400
    assert "model-provider key" in r.get_json()["error"]


def test_verify_aedk_accepts_valid_key(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    mock_resp = MagicMock(status_code=200)
    with patch("httpx.post", return_value=mock_resp):
        r = c.post("/api/setup/verify-aedk", json={"aedk": "aedk_validtest123"})
        assert r.status_code == 200
        d = r.get_json()
        assert d["valid"] is True
        assert "Founding vault connected" in d["message"]


def test_palantir_endpoint_returns_providers_and_models(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    r = c.get("/api/setup/palantir")
    assert r.status_code == 200
    d = r.get_json()
    assert d["status"] == "ok"
    p_ids = [p["id"] for p in d["providers"]]
    assert "anthropic" in p_ids
    assert "gemini" in p_ids
    assert "openai" in p_ids
    assert "local" in p_ids


def test_unified_setup_seals_both_keys(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    mock_resp_post = MagicMock(status_code=200)
    mock_resp_get = MagicMock(status_code=200)
    with patch("httpx.post", return_value=mock_resp_post), patch("httpx.get", return_value=mock_resp_get):
        r = c.post("/api/setup", json={
            "consent": True,
            "aedelgard_aedk": "aedk_test_seal_123",
            "provider": "anthropic",
            "key": "sk-ant-api03-testkey",
            "model": "claude-3-7-sonnet-20250219",
        })
        assert r.status_code == 200
        assert r.get_json()["status"] == "ok"
        env_text = (tmp_path / ".env").read_text()
        assert "AEDELGARD_AEDK=aedk_test_seal_123" in env_text
        assert "AGENT_PROVIDER=anthropic" in env_text
        assert "ANTHROPIC_API_KEY=sk-ant-api03-testkey" in env_text
        assert "ANTHROPIC_MODEL=claude-3-7-sonnet-20250219" in env_text

def test_setup_redirects_to_keys_when_aedk_present(tmp_path, monkeypatch):
    """If the body is already onboarded (aedk in .env), /setup redirects to /keys."""
    env_text = "AEDELGARD_AEDK=aedk_existing_12345\nAGENT_PROVIDER=aedelgard\n"
    (tmp_path / ".env").write_text(env_text, encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_AEDK", "aedk_existing_12345")
    c = _client(tmp_path, monkeypatch)
    r = c.get("/setup?reason=auth")
    assert r.status_code == 302
    assert r.headers["Location"] == "/keys?reason=auth"


def test_local_setup_needs_consent(tmp_path, monkeypatch):
    monkeypatch.delenv('AEDELGARD_AEDK', raising=False)
    c = _client(tmp_path, monkeypatch)
    r = c.post('/api/setup', json={'provider': 'openai', 'key': 'sk-synthetic'})
    assert r.status_code == 400
    assert not (tmp_path / 'local-keyring.enc').exists()


def test_local_setup_no_cloud_contact_or_plaintext_key(tmp_path, monkeypatch):
    from harness import local_keyring as lk
    monkeypatch.delenv('AEDELGARD_AEDK', raising=False)
    c = _client(tmp_path, monkeypatch)
    with patch('httpx.get', return_value=MagicMock(status_code=200)), \
         patch('httpx.post', side_effect=AssertionError('unexpected cloud POST')):
        r = c.post('/api/setup', json={'consent': True, 'provider': 'openai',
            'key': 'sk-synthetic-only', 'model': 'test-model'})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['local_only']
    assert lk.load(tmp_path / '.env')['openai']['key'] == 'sk-synthetic-only'
    assert 'sk-synthetic-only' not in (tmp_path / '.env').read_text()
    assert c.get('/setup').headers['Location'] == '/keys'


def test_local_setup_does_not_convert_existing_cloud_ring(tmp_path, monkeypatch):
    monkeypatch.setenv('AEDELGARD_AEDK', 'aedk_existing')
    c = _client(tmp_path, monkeypatch)
    r = c.post('/api/setup', json={'consent': True, 'provider': 'openai', 'key': 'sk-test'})
    assert r.status_code == 409
    assert not (tmp_path / 'local-keyring.enc').exists()


# ── Regression guards for the 2026-09-23 Palantír-linkage fix ──────────────

def test_palantir_providers_carry_modality_and_a_real_default(tmp_path, monkeypatch):
    """The model picker must expose each model's modality AND name a default.

    Bug (2026-09-23): _load_palantir_models dropped features/capability_profile,
    so no modality could ever surface; and every model was default=False, so no
    '(Recommended)' marker was ever shown. Design rule: 'multi-modality should
    be visible as soon as you pick the right family and model.'"""
    c = _client(tmp_path, monkeypatch)
    r = c.get("/api/setup/palantir")
    assert r.status_code == 200
    providers = {p["id"]: p for p in r.get_json()["providers"]}
    # Anthropic must have at least one model carrying modality metadata.
    caps_seen = set()
    for m in providers["anthropic"]["models"]:
        assert "capability_profile" in m and "features" in m
        caps_seen.update(m["capability_profile"])
    assert caps_seen, "no capability_profile reached the picker"
    # Exactly one default per provider that has models.
    for pid, p in providers.items():
        if p["models"]:
            defaults = [m["id"] for m in p["models"] if m.get("default")]
            assert len(defaults) == 1, f"{pid} has {len(defaults)} defaults: {defaults}"


def test_palantir_picker_excludes_non_text_producers(tmp_path, monkeypatch):
    """Voice/image/embedding-only models must never appear as a selectable brain.

    Mirrors Palantír's own text-producer guard (source: palantir/read/handler.py
    _is_text_model). Bug class fixed live 2026-09-23: gpt-live-1 (voice) and
    gpt-image-2.5-* (image-only) sat in the brain dropdown."""
    c = _client(tmp_path, monkeypatch)
    r = c.get("/api/setup/palantir")
    all_ids = {m["id"] for p in r.get_json()["providers"] for m in p["models"]}
    leaked = all_ids & {"gpt-live-1", "gpt-image-2.5-flare", "gpt-image-2.5-sunburst"}
    assert not leaked, f"non-text producers leaked into the brain picker: {leaked}"


def test_capabilities_follow_the_selected_model_not_the_first(tmp_path, monkeypatch):
    """probe-key must judge the SELECTED model, not prov_models[0].

    Bug (2026-09-23): capabilities were read from the model that happened to
    sort first for the provider, so changing the dropdown did nothing. This
    guard proves two different models of the same provider can yield different
    capability verdicts."""
    import tower.app as ta
    c = _client(tmp_path, monkeypatch)

    fake = {"provider": "anthropic", "status": "active", "models": [
        {"id": "claude-fable-5", "provider": "anthropic", "features": ["tool_use"],
         "capability_profile": ["tool_use"], "tier": "flagship"},
        {"id": "claude-sonnet-5", "provider": "anthropic",
         "features": ["tool_use", "prompt_caching", "thinking", "vision"],
         "capability_profile": ["tool_use", "vision"], "tier": "fast-flagship"},
    ]}
    mock_get = MagicMock(status_code=200)
    mock_get.json = lambda: fake
    mock_post = MagicMock(status_code=200)
    with patch("httpx.get", return_value=mock_get), patch("httpx.post", return_value=mock_post):
        r1 = c.post("/api/setup/probe-key", json={"provider": "anthropic",
            "key": "sk-ant-x", "model": "claude-fable-5"}).get_json()
        r2 = c.post("/api/setup/probe-key", json={"provider": "anthropic",
            "key": "sk-ant-x", "model": "claude-sonnet-5"}).get_json()
    assert r1["model"] == "claude-fable-5" and r2["model"] == "claude-sonnet-5"
    # The vision-capable model must report vision; the text-only one must not.
    assert r1["capabilities"]["vision"] is False
    assert r2["capabilities"]["vision"] is True
