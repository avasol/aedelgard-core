"""THE TRIAGE (v0.19.5) — a defective stored key is dismissed at startup,
not discovered one dead turn at a time.

Field feedback (2026-07-12, second round): the body booted politely into a
chat that could only fail, and a /keys attach that failed did so in silence —
no receipt, no .env write, no trace. Three laws here:
  1. /chat triages the stored key at the door and routes to /keys when it
     could never travel in an HTTP header.
  2. /api/keys GET exposes the triage so the page can name the wound.
  3. A keys-add success is claimed only after re-reading .env (substance),
     and every refusal is logged to body.log.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0] / ".."))

from harness.keyring import env_carries, BRAIN_KEY_VARS  # noqa: E402

WOUNDED_KEY = "sk-ant-api03-" + "a" * 29 + "\u25b8" + "b" * 50


# ── env_carries: verify by substance ─────────────────────────────────────────

def test_env_carries_round_trip(tmp_path):
    p = tmp_path / ".env"
    p.write_text("AGENT_PROVIDER=anthropic\nANTHROPIC_API_KEY=sk-ant-real\n",
                 encoding="utf-8")
    assert env_carries(p, "ANTHROPIC_API_KEY", "sk-ant-real")
    assert not env_carries(p, "ANTHROPIC_API_KEY", "sk-ant-other")


def test_env_carries_missing_file(tmp_path):
    assert not env_carries(tmp_path / "nope.env", "X", "y")


def test_brain_key_vars_cover_keyed_providers():
    for slot in ("anthropic", "gemini", "openai", "aedelgard"):
        assert slot in BRAIN_KEY_VARS


# ── The boot triage on /chat ─────────────────────────────────────────────────

class _Agent:
    """Minimal stand-in: chat_page only checks `agent is None`."""


def _tower(tmp_path, monkeypatch, agent=None):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    from tower.app import create_tower
    app = create_tower(agent=agent, scheduler=None)
    return app.test_client()


def test_chat_triages_wounded_key_to_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", WOUNDED_KEY)
    c = _tower(tmp_path, monkeypatch, agent=_Agent())
    r = c.get("/chat")
    assert r.status_code == 302
    assert "/keys" in r.headers["Location"]


def test_chat_serves_normally_with_clean_key(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-" + "a" * 80)
    c = _tower(tmp_path, monkeypatch, agent=_Agent())
    assert c.get("/chat").status_code == 200


def test_keyless_body_still_routes_to_setup_first(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", WOUNDED_KEY)
    c = _tower(tmp_path, monkeypatch, agent=None)
    r = c.get("/chat")
    assert r.status_code == 302
    assert "/setup" in r.headers["Location"]


def test_local_brain_has_no_key_to_triage(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER", "local")
    monkeypatch.setenv("ANTHROPIC_API_KEY", WOUNDED_KEY)  # irrelevant slot
    c = _tower(tmp_path, monkeypatch, agent=_Agent())
    assert c.get("/chat").status_code == 200


# ── The banner's data ────────────────────────────────────────────────────────

def test_api_keys_exposes_triage(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", WOUNDED_KEY)
    c = _tower(tmp_path, monkeypatch)
    j = c.get("/api/keys").get_json()
    assert j["triage"] is not None
    assert j["triage"]["provider"] == "anthropic"
    assert "U+25B8" in j["triage"]["defect"]


def test_api_keys_triage_null_when_clean(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-" + "a" * 80)
    c = _tower(tmp_path, monkeypatch)
    assert c.get("/api/keys").get_json()["triage"] is None
