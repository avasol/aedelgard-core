"""v0.7.2 THE HONEST DOOR — the error taxonomy that decides who gets routed
to the re-summon gate, and the hard guards on deliberate mind-erasure.

The rule under test: ONLY terminal credential failures (401/403 auth class)
open the door. Transient errors (429/5xx/timeouts) must never bounce a user
to the gate — that would teach them the gate means nothing.
"""

import httpx
import pytest

import anthropic

from harness.error_humanizer import is_terminal_auth
from harness.providers import ProviderAuthError


def _api_error(cls, status):
    """Build a real anthropic SDK error without a network call."""
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    resp = httpx.Response(status, request=req, json={
        "type": "error",
        "error": {"type": "authentication_error", "message": "invalid x-api-key"},
    })
    return cls(message="err", response=resp, body=None)


# ── terminal: the door opens ─────────────────────────────────────────

def test_authentication_error_is_terminal():
    assert is_terminal_auth(_api_error(anthropic.AuthenticationError, 401))


def test_permission_error_is_terminal():
    assert is_terminal_auth(_api_error(anthropic.PermissionDeniedError, 403))


def test_provider_auth_error_is_terminal():
    assert is_terminal_auth(ProviderAuthError("Aedelgard session mint HTTP 401"))


# ── NOT terminal: the door stays shut ────────────────────────────────

def test_rate_limit_is_not_terminal():
    assert not is_terminal_auth(_api_error(anthropic.RateLimitError, 429))


def test_server_error_is_not_terminal():
    assert not is_terminal_auth(_api_error(anthropic.InternalServerError, 500))


def test_generic_runtime_error_is_not_terminal():
    # e.g. relay 502, "no response payload" — transient plumbing, not a dead key
    assert not is_terminal_auth(RuntimeError("Aedelgard relay HTTP 502: upstream"))


def test_bad_request_credit_balance_is_not_terminal():
    # billing exhaustion: the key is fine; re-keying would not help
    assert not is_terminal_auth(_api_error(anthropic.BadRequestError, 400))


# ── the erase guard ──────────────────────────────────────────────────

def test_erase_refuses_outside_home(tmp_path, monkeypatch):
    """The hard guard: AEDELGARD_DOTENV pointing anywhere that is not a
    dot-directory under $HOME must be refused — a misconfigured env var
    must never become rm -rf."""
    from tower.app import create_tower
    from unittest.mock import MagicMock

    monkeypatch.setenv("AEDELGARD_DOTENV", "/etc/.env")  # not under home
    app = create_tower(agent=MagicMock(conversations={}), scheduler=None)
    client = app.test_client()
    r = client.post("/api/mind/erase", json={"confirm": "ERASE MY MIND"})
    assert r.status_code == 400
    assert "Refusing" in r.get_json()["error"]


def test_erase_requires_exact_phrase(monkeypatch):
    from tower.app import create_tower
    from unittest.mock import MagicMock

    monkeypatch.setenv("AEDELGARD_DOTENV", "/etc/.env")
    app = create_tower(agent=MagicMock(conversations={}), scheduler=None)
    client = app.test_client()
    r = client.post("/api/mind/erase", json={"confirm": "erase my mind"})
    assert r.status_code == 400
    assert "exact phrase" in r.get_json()["error"]


def test_broker_inference_refusal_is_terminal_auth():
    """When the broker refuses inference (or key missing), it is a terminal
    auth / configuration failure, routing user to /keys instead of 500."""
    err = ProviderAuthError("Aedelgard does not serve inference. Attach your provider key on /keys to power the thinking brain.")
    assert is_terminal_auth(err)
