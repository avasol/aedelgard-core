"""Acceptance tests for hardening POST /api/keychain/reveal and GET /api/aedk.

Two defense-in-depth layers:
1. harness/safety.py floors any shell command targeting /api/keychain/reveal or
   /api/aedk at DEFCON 1 (the Warden's floor, non-lowerable).
2. Tower requires a per-boot X-Aedelgard-Reveal-Token (embedded only in
   interactive HTML pages, never in JSON APIs), plus loopback-only,
   Sec-Fetch-Site cross-site refusal, and Cache-Control: no-store on both
   POST /api/keychain/reveal and GET /api/aedk.
"""
from __future__ import annotations

import pytest

from harness import keyring as kr
from harness.safety import classify_command
from tower.app import create_tower
from _tower_login import log_in

OPENAI = "sk-proj-reveal-hardening-secret-9876543210"
AEDK = "aedk_live_hardening_secret_00112233445566778899"


@pytest.fixture
def hardened_body(tmp_path, monkeypatch):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        f"AEDELGARD_AEDK={AEDK}\n"
        "AEDELGARD_BROKER_URL=https://api.example.invalid\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.delenv("AEDELGARD_BROKER_URL", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(dotenv))
    kr.save(dotenv, AEDK, {"openai": {"key": OPENAI}})
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app, app.test_client()


# ── Layer 1: harness/safety.py DEFCON 1 floor ───────────────────────────────

@pytest.mark.parametrize("cmd", [
    "curl -s http://127.0.0.1:8080/api/aedk",
    "curl -s -X POST http://localhost:8080/api/keychain/reveal -d '{\"kind\":\"slot\",\"id\":\"openai\"}'",
    "wget -qO- http://127.0.0.1:8080/api/aedk",
    "python3 -c \"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/api/aedk').read())\"",
    "powershell -Command \"Invoke-RestMethod http://127.0.0.1:8080/api/keychain/reveal -Method Post\"",
    "curl http://[::1]:8080/API/AEDK",
    "curl -X POST http://127.0.0.1:8080/API/KEYCHAIN/REVEAL",
])
def test_safety_floors_reveal_and_aedk_shell_calls_at_defcon(cmd):
    assert classify_command(cmd) == "defcon", f"expected defcon for: {cmd}"


@pytest.mark.parametrize("cmd", [
    "curl -s http://127.0.0.1:8080/api/keychain",
    "curl -s http://127.0.0.1:8080/healthz",
])
def test_safety_does_not_defcon_non_reveal_tower_reads(cmd):
    assert classify_command(cmd) != "defcon", f"should not defcon: {cmd}"


# ── Layer 2: Tower reveal token + loopback + cross-site + no-store ──────────

def test_keychain_reveal_requires_valid_reveal_token(hardened_body):
    app, client = hardened_body
    token = app.config.get("REVEAL_TOKEN")
    assert isinstance(token, str) and len(token) >= 24

    ask = {"kind": "slot", "id": "openai"}
    r_missing = client.post("/api/keychain/reveal", json=ask)
    assert r_missing.status_code == 403
    assert OPENAI not in r_missing.get_data(as_text=True)

    r_wrong = client.post(
        "/api/keychain/reveal",
        json=ask,
        headers={"X-Aedelgard-Reveal-Token": "wrong-token"},
    )
    assert r_wrong.status_code == 403
    assert OPENAI not in r_wrong.get_data(as_text=True)

    r_ok = client.post(
        "/api/keychain/reveal",
        json=ask,
        headers={"X-Aedelgard-Reveal-Token": token},
    )
    assert r_ok.status_code == 200
    assert r_ok.get_json() == {"kind": "slot", "id": "openai", "value": OPENAI}
    assert "no-store" in r_ok.headers.get("Cache-Control", "")


def test_get_aedk_requires_token_loopback_same_origin_and_no_store(hardened_body, monkeypatch):
    app, client = hardened_body
    log_in(client, monkeypatch)   # past the Tower login, /api/aedk still answers this machine only
    token = app.config.get("REVEAL_TOKEN")
    assert isinstance(token, str) and len(token) >= 24

    r_missing = client.get("/api/aedk")
    assert r_missing.status_code == 403
    assert AEDK not in r_missing.get_data(as_text=True)

    r_wrong = client.get("/api/aedk", headers={"X-Aedelgard-Reveal-Token": "nope"})
    assert r_wrong.status_code == 403
    assert AEDK not in r_wrong.get_data(as_text=True)

    r_far = client.get(
        "/api/aedk",
        headers={"X-Aedelgard-Reveal-Token": token},
        environ_base={"REMOTE_ADDR": "192.168.1.20"},
    )
    assert r_far.status_code == 403
    assert AEDK not in r_far.get_data(as_text=True)

    r_xs = client.get(
        "/api/aedk",
        headers={"X-Aedelgard-Reveal-Token": token, "Sec-Fetch-Site": "cross-site"},
    )
    assert r_xs.status_code == 403
    assert AEDK not in r_xs.get_data(as_text=True)

    r_ok = client.get("/api/aedk", headers={"X-Aedelgard-Reveal-Token": token})
    assert r_ok.status_code == 200
    assert r_ok.get_json() == {"present": True, "key": AEDK}
    assert "no-store" in r_ok.headers.get("Cache-Control", "")


def test_reveal_token_embedded_in_html_only_never_in_json_apis(hardened_body):
    app, client = hardened_body
    token = app.config.get("REVEAL_TOKEN")
    assert isinstance(token, str) and len(token) >= 24

    keys_html = client.get("/keys").get_data(as_text=True)
    assert f'name="ae-reveal-token" content="{token}"' in keys_html

    # Render chat.html through Flask's context processor to confirm it also embeds the token
    with app.test_request_context("/chat"):
        from flask import render_template
        chat_html = render_template("chat.html", body_version="t", shell_version="")
    assert f'name="ae-reveal-token" content="{token}"' in chat_html

    for api_path in ("/api/keychain", "/api/keys"):
        resp = client.get(api_path)
        assert token not in resp.get_data(as_text=True), f"token leaked in {api_path}"
