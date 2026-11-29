"""THE CLEAN KEY (v0.19.4) — a credential that can't travel in an ASCII HTTP
header is refused at every door, in human words.

Field wound (2026-07-12, the first family user): a stored ANTHROPIC_API_KEY
carried a U+25B8 ('▸') at position 42. Every turn died inside httpx's
_normalize_header_value as `'ascii' codec can't encode character '\\u25b8'`,
across three releases, because the failing constant was the KEY ITSELF —
data, not pipes. These tests reproduce that exact key and demand a sentence
instead of a traceback at each layer: keyring validator, provider seam,
error humanizer, and both Tower doors (/api/setup, /api/keys).
"""

import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[0] / ".."))

from harness.keyring import secret_defect  # noqa: E402

# Her key, reconstructed in shape: ▸ at position 42 of the value.
WOUNDED_KEY = "sk-ant-api03-" + "a" * 29 + "\u25b8" + "b" * 50
assert WOUNDED_KEY[42] == "\u25b8"


# ── The validator ─────────────────────────────────────────────────────────────

def test_clean_key_passes():
    assert secret_defect("sk-ant-api03-" + "a" * 80) is None


def test_empty_is_the_callers_concern():
    assert secret_defect("") is None


def test_triangle_at_42_is_named():
    d = secret_defect(WOUNDED_KEY)
    assert d is not None
    assert "U+25B8" in d
    assert "position 42" in d


def test_interior_whitespace_is_a_defect():
    # A key reflowed by a chat app can gain an interior space or newline.
    assert secret_defect("sk-ant-aaa bbb") is not None
    assert secret_defect("sk-ant-aaa\nbbb") is not None


def test_smart_quote_is_a_defect():
    assert secret_defect("sk-ant-\u2019abc") is not None


# ── The provider seam ─────────────────────────────────────────────────────────

def test_anthropic_provider_refuses_wounded_key(monkeypatch):
    from harness.providers import AnthropicProvider
    monkeypatch.setenv("ANTHROPIC_API_KEY", WOUNDED_KEY)
    p = AnthropicProvider()
    with pytest.raises(RuntimeError) as exc:
        asyncio.run(
            p.complete(model="claude-test", max_tokens=10,
                       system=[], tools=[], messages=[]))
    msg = str(exc.value)
    assert "Keys page" in msg
    assert "U+25B8" in msg


def test_anthropic_provider_clean_key_reaches_sdk(monkeypatch):
    """A clean key must NOT trip the guard — the call proceeds to the SDK
    (and fails there only because the key is fake, which is fine: the guard
    itself must be transparent to clean keys)."""
    from harness.providers import AnthropicProvider
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-" + "a" * 80)
    p = AnthropicProvider()
    assert p._key_defect is None


def test_injected_client_skips_the_guard():
    """Tests and shims inject their own client; the guard must not block them."""
    from harness.providers import AnthropicProvider
    p = AnthropicProvider(client=object())
    assert p._key_defect is None


# ── The humanizer ─────────────────────────────────────────────────────────────

def test_humanizer_translates_codec_death():
    from harness.error_humanizer import humanize_anthropic_error
    e = UnicodeEncodeError("ascii", WOUNDED_KEY, 42, 43,
                           "ordinal not in range(128)")
    msg = humanize_anthropic_error(e)
    assert msg is not None
    assert "U+25B8" in msg
    assert "position 42" in msg
    assert "Keys page" in msg


# ── The Tower doors ───────────────────────────────────────────────────────────

def _tower(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    return app.test_client()


def test_setup_door_refuses_wounded_key(tmp_path, monkeypatch):
    c = _tower(tmp_path, monkeypatch)
    r = c.post("/api/setup", json={
        "provider": "anthropic",
        "anthropic_api_key": WOUNDED_KEY,
        "consent": True,
    })
    assert r.status_code == 400
    err = r.get_json()["error"]
    assert "U+25B8" in err
    # And the wounded key must never have been written to disk.
    envp = tmp_path / ".env"
    assert not envp.exists() or "\u25b8" not in envp.read_text(encoding="utf-8")


def test_keys_door_refuses_wounded_key(tmp_path, monkeypatch):
    c = _tower(tmp_path, monkeypatch)
    r = c.post("/api/keys", json={"id": "anthropic", "key": WOUNDED_KEY})
    assert r.status_code == 400
    assert "U+25B8" in r.get_json()["error"]


def test_keys_door_refuses_wounded_endpoint(tmp_path, monkeypatch):
    c = _tower(tmp_path, monkeypatch)
    r = c.post("/api/keys", json={
        "id": "custom", "key": "sk-clean" + "a" * 20,
        "base_url": "https://example.com/\u25b8/v1"})
    assert r.status_code == 400
    assert "U+25B8" in r.get_json()["error"]


def test_keys_door_attaches_key_while_on_broker_anchor(tmp_path, monkeypatch):
    """Attachment on /keys while thinking on broker must seal into keyring,
    leave .env on broker anchor, return 200, and NOT relaunch."""
    import unittest.mock as mock
    from harness import keyring as kr
    envp = tmp_path / ".env"
    envp.write_text("AEDELGARD_AEDK=aedk_test1234567890\nAGENT_PROVIDER=aedelgard\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_AEDK", "aedk_test1234567890")
    # The host shell may export a DIFFERENT provider (the runner's own
    # brain). The door must read the body's .env, not inherit that.
    monkeypatch.setenv("AGENT_PROVIDER", "anthropic")
    c = _tower(tmp_path, monkeypatch)
    clean_key = "sk-ant-api03-" + "a" * 80
    mock_resp = mock.MagicMock(status_code=200)
    with mock.patch("httpx.get", return_value=mock_resp), \
         mock.patch("harness.keyring.KeyringSyncClient"):
        r = c.post("/api/keys", json={"id": "anthropic", "key": clean_key})
    assert r.status_code == 200
    data = r.get_json()
    assert data["status"] == "ok"
    assert data["relaunch"] is False
    ring = kr.load(envp, "aedk_test1234567890")
    assert "anthropic" in ring
    assert ring["anthropic"]["key"] == clean_key
    assert "ANTHROPIC_API_KEY" not in envp.read_text(encoding="utf-8")


def test_keys_door_attaches_key_while_active_provider(tmp_path, monkeypatch):
    """Updating a key for the currently active provider must update keyring,
    rewrite .env with the new key, and signal relaunch."""
    import unittest.mock as mock
    from harness import keyring as kr
    envp = tmp_path / ".env"
    envp.write_text("AEDELGARD_AEDK=aedk_test1234567890\nAGENT_PROVIDER=anthropic\nANTHROPIC_API_KEY=sk-ant-old\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_AEDK", "aedk_test1234567890")
    monkeypatch.setenv("AGENT_PROVIDER", "anthropic")
    c = _tower(tmp_path, monkeypatch)
    clean_key = "sk-ant-api03-" + "b" * 80
    mock_resp = mock.MagicMock(status_code=200)
    with mock.patch("httpx.get", return_value=mock_resp), \
         mock.patch("harness.keyring.KeyringSyncClient"):
        r = c.post("/api/keys", json={"id": "anthropic", "key": clean_key})
    assert r.status_code == 200
    data = r.get_json()
    assert data["status"] == "ok"
    assert data["relaunch"] is True
    ring = kr.load(envp, "aedk_test1234567890")
    assert ring.get("_active") == "anthropic"
    assert ring["anthropic"]["key"] == clean_key
    assert f"ANTHROPIC_API_KEY={clean_key}" in envp.read_text(encoding="utf-8")


def test_humanizer_translates_credit_balance_exhaustion():
    import httpx
    import anthropic
    from harness.error_humanizer import humanize_anthropic_error
    req = httpx.Request('POST', 'https://api.anthropic.com/v1/messages')
    resp = httpx.Response(400, request=req, json={
        'type': 'error',
        'error': {'type': 'invalid_request_error', 'message': 'Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing to upgrade or purchase credits.'},
    })
    exc = anthropic.BadRequestError(message='err', response=resp, body=resp.json())
    msg = humanize_anthropic_error(exc)
    assert msg is not None
    assert 'credit balance exhausted' in msg.lower()
    assert 'console.anthropic.com/settings/plans' in msg
    assert '/compact' not in msg


def test_env_get_reads_the_file_not_the_process(tmp_path, monkeypatch):
    from harness.keyring import env_get
    envp = tmp_path / ".env"
    envp.write_text("# c\nAGENT_PROVIDER=aedelgard\nX='q'\n", encoding="utf-8")
    monkeypatch.setenv("AGENT_PROVIDER", "anthropic")
    assert env_get(envp, "AGENT_PROVIDER") == "aedelgard"
    assert env_get(envp, "X") == "q"
    assert env_get(envp, "MISSING") is None
    assert env_get(tmp_path / "nope", "AGENT_PROVIDER") is None
