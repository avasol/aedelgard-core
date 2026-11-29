"""PROTECTED — Unsealed vault-pill threshold stays aligned with mind_sync cadence.

Backend continuous backup enforces MIN_GAP_SECS (600 s) and MAX_LAG_SECS (1800 s).
A frontend warning hardcoded at 300 s alarms on every healthy active body.
The single source of truth is harness.mind_sync.STALE_AFTER_SECS, exposed by
GET /api/sync/shadow and honoured by chat.html + signal-bar.js.
"""
from __future__ import annotations

import time
from types import SimpleNamespace

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page

INIT = (
    "window.streams=[];window.EventSource=class{constructor(u){this.url=u;this.readyState=1;"
    "streams.push(this);}close(){this.readyState=2;}};"
    "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
)

IDLE = {
    "brain_busy": False, "drone_running": 0, "drone_waiting": 0, "pending_wake": False,
    "heartbeat": {"enabled": False},
    "next_action": {"state": "ready", "owner": "none", "counts": {}},
}
HEALTHY = {
    "drawers": 1200, "kg_active": 40, "queue_pending": 0, "queue_warn": False,
    "chroma_warn": False, "chroma_mb": 42.0,
}
SEALED = {
    "aedk_present": True, "continuous": True, "dirty": False,
    "last_push_at": time.time() - 30, "last_result": "ok",
    "stale_after_s": 2100,
}


def _api(shadow: dict) -> dict:
    return {
        "/api/history": {"history": history()},
        "/api/model": MODEL,
        "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL,
        "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False},
        "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/activity": IDLE,
        "/api/readiness": {"ready": True, "summary": "ok"},
        "/api/palace-stats": HEALTHY,
        "/api/sync/shadow": shadow,
        "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
    }


def _open(fn, shadow: dict):
    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        page.wait_for_selector("#sigMemory[data-state]")
        return fn(page)

    return open_page(
        "chat.html", "/", wrapped,
        ctx={"body_version": "t", "shell_version": ""},
        api=_api(shadow),
        viewport=(1280, 900),
        init_script=INIT,
    )


def _read_vault(page):
    return (
        page.locator("#sigVault").get_attribute("data-state"),
        page.locator("#sigVault .sig-text").inner_text(),
        page.locator("#sigVault").get_attribute("title") or "",
    )


def test_stale_after_constant_exceeds_max_lag():
    from harness import mind_sync as ms

    assert hasattr(ms, "STALE_AFTER_SECS")
    assert ms.STALE_AFTER_SECS == ms.MAX_LAG_SECS + 300
    assert ms.STALE_AFTER_SECS >= ms.MAX_LAG_SECS > ms.MIN_GAP_SECS


def test_api_sync_shadow_exposes_stale_after_s(tmp_path, monkeypatch):
    from harness import mind_sync as ms
    from tower.app import create_tower

    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "memory").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("AEDELGARD_AEDK", "aedk_test_token")
    monkeypatch.setenv("AEDELGARD_BROKER_URL", "https://example.invalid")

    agent = SimpleNamespace(
        memory=SimpleNamespace(
            config_dir=str(tmp_path / "config"),
            memory_dir=str(tmp_path / "memory"),
        ),
        provider=None,
    )
    app = create_tower(agent)
    client = app.test_client()
    resp = client.get("/api/sync/shadow")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["stale_after_s"] == ms.STALE_AFTER_SECS


def test_browser_stays_quiet_inside_normal_sync_window():
    """A dirty mind 15 minutes after its last seal is inside MAX_LAG_SECS (30 m): stay quiet."""
    shadow = dict(SEALED, dirty=True, last_push_at=time.time() - 900, stale_after_s=2100)
    (state, text, _title), errors, _ = _open(_read_vault, shadow)
    assert errors == []
    assert (state, text) == ("ok", "")


def test_browser_warns_past_stale_after_s_with_matching_minutes():
    """Past stale_after_s (40 m > 35 m), the vault pill warns and names the real window."""
    shadow = dict(SEALED, dirty=True, last_push_at=time.time() - 2400, stale_after_s=2100)

    def fn(page):
        page.wait_for_selector("#sigVault[data-state='warn']")
        return _read_vault(page)

    (state, text, title), errors, _ = _open(fn, shadow)
    assert errors == []
    assert (state, text) == ("warn", "Unsealed")
    assert "35 minutes" in title
    assert "over 5 minutes" not in title


def test_browser_respects_dynamic_stale_after_s_from_api():
    """If the API reports a custom threshold (600 s = 10 m), the browser uses it."""
    shadow = dict(SEALED, dirty=True, last_push_at=time.time() - 720, stale_after_s=600)

    def fn(page):
        page.wait_for_selector("#sigVault[data-state='warn']")
        return _read_vault(page)

    (state, text, title), errors, _ = _open(fn, shadow)
    assert errors == []
    assert (state, text) == ("warn", "Unsealed")
    assert "10 minutes" in title


def test_browser_seal_failed_still_alarms_immediately():
    """An actual backup error must alarm right away even 5 seconds after the last push."""
    shadow = dict(
        SEALED, dirty=True, last_push_at=time.time() - 5,
        last_result="error: broker unreachable", stale_after_s=2100,
    )

    def fn(page):
        page.wait_for_selector("#sigVault[data-state='bad']")
        return _read_vault(page)

    (state, text, _title), errors, _ = _open(fn, shadow)
    assert errors == []
    assert (state, text) == ("bad", "Seal failed")
