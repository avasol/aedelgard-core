"""Acceptance tests for Gap 1: authorized LAN/private-network Tower approvals."""
from __future__ import annotations

import asyncio

from harness import ui_approval
from tower.app import create_tower
from _tower_login import log_in


def _with_pending_gate(app):
    loop = asyncio.new_event_loop()
    fut = loop.create_future()
    aid = "omnichannel_guard_01"
    ui_approval._pending[aid] = {
        "fut": fut,
        "loop": loop,
        "command": "rm -rf /tmp/test-guard",
        "tier": "red",
        "ts": 0.0,
        "seen": False,
        "deadline": 9999999999.0,
        "timeout_minutes": 30,
        "surface": None,
    }
    return loop, fut, aid


def test_private_lan_refused_when_tower_host_is_loopback(tmp_path, monkeypatch):
    monkeypatch.setenv("TOWER_HOST", "127.0.0.1")
    monkeypatch.delenv("TOWER_ALLOWED_HOSTS", raising=False)
    app = create_tower(agent=None)
    client = app.test_client()
    token = app.config["APPROVAL_TOKEN"]
    loop, fut, aid = _with_pending_gate(app)
    try:
        r = client.post(
            f"/api/approval/{aid}",
            json={"allow": True},
            headers={"X-Aedelgard-Approval-Token": token},
            environ_base={"REMOTE_ADDR": "10.0.3.219"},
        )
        assert r.status_code == 403
        assert not fut.done()
    finally:
        ui_approval._pending.pop(aid, None)
        loop.close()


def test_private_lan_allowed_when_tower_host_exposed_and_token_valid(tmp_path, monkeypatch):
    monkeypatch.setenv("TOWER_HOST", "0.0.0.0")
    app = create_tower(agent=None)
    client = app.test_client()
    log_in(client, monkeypatch, "10.0.3.219")   # off-host, the Tower login comes first
    token = app.config["APPROVAL_TOKEN"]
    loop, fut, aid = _with_pending_gate(app)
    try:
        # Private RFC 1918 IP with valid token -> 200
        r_ok = client.post(
            f"/api/approval/{aid}",
            json={"allow": True},
            headers={"X-Aedelgard-Approval-Token": token},
            environ_base={"REMOTE_ADDR": "10.0.3.219"},
        )
        assert r_ok.status_code == 200, r_ok.get_json()
        assert r_ok.get_json() == {"status": "ok", "allow": True}
        assert loop.run_until_complete(asyncio.wait_for(fut, timeout=1.0)) is True
    finally:
        ui_approval._pending.pop(aid, None)
        loop.close()


def test_public_ip_and_missing_token_still_refused_even_when_exposed(tmp_path, monkeypatch):
    monkeypatch.setenv("TOWER_HOST", "0.0.0.0")
    app = create_tower(agent=None)
    client = app.test_client()
    token = app.config["APPROVAL_TOKEN"]
    loop, fut, aid = _with_pending_gate(app)
    try:
        # Public IP even with valid token -> 403
        r_pub = client.post(
            f"/api/approval/{aid}",
            json={"allow": True},
            headers={"X-Aedelgard-Approval-Token": token},
            environ_base={"REMOTE_ADDR": "192.0.2.55"},
        )
        assert r_pub.status_code == 403
        assert not fut.done()

        # Private IP without token -> 403
        r_notok = client.post(
            f"/api/approval/{aid}",
            json={"allow": True},
            environ_base={"REMOTE_ADDR": "10.0.3.219"},
        )
        assert r_notok.status_code == 403
        assert not fut.done()

        # Private IP cross-site -> 403
        r_xs = client.post(
            f"/api/approval/{aid}",
            json={"allow": True},
            headers={"X-Aedelgard-Approval-Token": token, "Sec-Fetch-Site": "cross-site"},
            environ_base={"REMOTE_ADDR": "10.0.3.219"},
        )
        assert r_xs.status_code == 403
        assert not fut.done()
    finally:
        ui_approval._pending.pop(aid, None)
        loop.close()


def test_reveal_guard_remains_strict_loopback_even_when_tower_exposed(tmp_path, monkeypatch):
    monkeypatch.setenv("TOWER_HOST", "0.0.0.0")
    app = create_tower(agent=None)
    client = app.test_client()
    log_in(client, monkeypatch, "10.0.3.219")   # past the Tower login, reveal stays loopback-only
    reveal_tok = app.config["REVEAL_TOKEN"]
    r = client.post(
        "/api/keychain/reveal",
        json={"kind": "aedk"},
        headers={"X-Aedelgard-Reveal-Token": reveal_tok},
        environ_base={"REMOTE_ADDR": "10.0.3.219"},
    )
    assert r.status_code == 403
