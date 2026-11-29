"""The Aedelgard-key door in first-run setup — cross-body regression guard.

Field report (2026-09-30): "upon start it asks me for a brain key.
... I was actually going to enter an Aedelgard key (an existing mind's) and there is no
place for it. This should be a clear DO YOU HAVE AN EXISTING MIND (Aedelgard)
section -- OR -- insert key for brain. This cuts across all bodies."

Two defects, both in the FRONT DOOR (tower/templates/setup.html — Mind-side, so
this template ships to ALL THREE bodies):
  1. The Aedelgard key hid inside a collapsed <details> labelled "cloud backup
     key" — framed as an accessory, not as "this is your mind".
  2. The provider grid (Movement 2) had NO 'aedelgard' entry — the backend
     /api/setup supports provider="aedelgard" (THE HOMECOMING: restores mind +
     keyring), but selectedProvider could never become "aedelgard", so that path
     was unreachable from the UI.

These tests pin the door open: server-side the contract, template-side the door.
Run: python -m pytest tests/test_setup_aedelgard_door.py -q
"""

from unittest.mock import MagicMock, patch
from pathlib import Path

from tower.app import create_tower

ROOT = Path(__file__).resolve().parent.parent
SETUP_HTML = ROOT / "tower" / "templates" / "setup.html"


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


# ── Server contract: provider="aedelgard" is a first-class brain ────────────

def test_setup_accepts_aedelgard_as_the_brain(tmp_path, monkeypatch):
    """The Aedelgard key alone must configure a working mind — no model key.

    This is the whole point of the door: a returning user pastes ONE key and the
    body thinks through the Aedelgard broker."""
    c = _client(tmp_path, monkeypatch)
    with patch("httpx.post", return_value=MagicMock(status_code=200)), \
         patch("httpx.get", return_value=MagicMock(status_code=200)), \
         patch("harness.keyring.rewrite_env", side_effect=_passthrough_env(tmp_path)):
        r = c.post("/api/setup", json={
            "consent": True,
            "provider": "aedelgard",
            "aedelgard_aedk": "aedk_returning_mind_123",
            "aedelgard_broker_url": "https://hq.aedelgard.com",
        })
    assert r.status_code == 200, r.get_json()
    env_text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "AEDELGARD_AEDK=aedk_returning_mind_123" in env_text
    assert "AGENT_PROVIDER=aedelgard" in env_text
    # No model-provider key was required or written.
    assert "ANTHROPIC_API_KEY" not in env_text


# harness.keyring.rewrite_env does live network work (keyring pull); stub it to
# write the same lines the real one writes, so the test stays offline.
def _passthrough_env(tmp_path):
    def _fn(dotenv, keyring_data, aedk, broker):
        Path(dotenv).write_text(
            "# Written by the Aedelgard body first-run setup.\n"
            "AGENT_PROVIDER=aedelgard\n"
            "TOWER_HOST=127.0.0.1\nTOWER_PORT=8080\n"
            f"AEDELGARD_BROKER_URL={broker}\nAEDELGARD_AEDK={aedk}\n",
            encoding="utf-8")
    return _fn


def test_setup_rejects_a_model_key_in_the_aedelgard_field(tmp_path, monkeypatch):
    """The mis-paste guard from the existing flow must still hold."""
    c = _client(tmp_path, monkeypatch)
    r = c.post("/api/setup", json={
        "consent": True, "provider": "aedelgard",
        "aedelgard_aedk": "sk-ant-oops",
    })
    assert r.status_code == 400
    assert "model-provider key" in r.get_json()["error"]


# ── Front door: the template must OFFER the door on every body ──────────────

def test_template_offers_aedelgard_as_a_provider_card():
    html = SETUP_HTML.read_text(encoding="utf-8")
    assert 'id: "aedelgard"' in html, "the Aedelgard brain card must exist"
    assert "AEDELGARD_PROVIDER" in html
    # and it must be merged into every list the picker renders from, or it will
    # vanish on a body where Palantír returns providers.
    assert html.count("AEDELGARD_PROVIDER, ...aedelstenProviders") >= 4


def test_template_no_longer_buries_the_aedelgard_key():
    html = SETUP_HTML.read_text(encoding="utf-8")
    # The old, invisible framing must be gone.
    assert "cloud backup key" not in html, "the buried <details> framing must be gone"
    # The door must be visible (not wrapped in a collapsed <details>).
    assert 'id="doorExisting"' in html
    assert "Do you already have an Aedelgard mind?" in html


def test_template_handles_the_aedelgard_brain_without_a_second_key():
    html = SETUP_HTML.read_text(encoding="utf-8")
    # verifyKey and awaken must both special-case the aedelgard provider.
    assert "provider === 'aedelgard'" in html
    assert "selectedProvider === 'aedelgard'" in html
    # It must fall back to the step-1 key rather than asking twice.
    assert "key = verifiedAedk" in html


def test_connecting_the_key_pre_selects_the_aedelgard_brain():
    """A returning user should not have to also pick the brain by hand."""
    html = SETUP_HTML.read_text(encoding="utf-8")
    assert "selectedProvider = 'aedelgard';" in html
