"""Wave 1B security hardening acceptance tests (unit / Flask test client).

Covers:
1. Per-boot `APPROVAL_TOKEN` (`X-Aedelgard-Approval-Token`) required on
   `POST /api/approval/<id>` — unauthenticated, wrong, non-ASCII, cross-site,
   and non-loopback POSTs are refused with 403 while leaving the gate pending.
2. `APPROVAL_TOKEN` is scoped strictly to chat pages (`/`, `/chat`) — absent
   from `/keys`, `/key`, `/palace`, `/media`, `/scars`, `/backup`, `/setup`,
   `/guide`, and never leaked in JSON APIs (`/api/approvals`, `/api/keychain`,
   `/healthz`).
3. Honest attribution in `POST /api/scars/retire`: authenticated requests with
   a valid `X-Aedelgard-Approval-Token` log `"by the human, via Tower > Mind"`;
   unauthenticated local requests NEVER claim `"by the human"` and instead log
   `"via Tower > Mind (unauthenticated local request)"`.
4. `tower/static/signal-skills.js` attaches `X-Aedelgard-Approval-Token` from
   `<meta name="ae-approval-token">` on POST requests.

Browser end-to-end verification lives in `tests/test_security_wave1b_browser.py`.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from flask import render_template_string

ROOT = Path(__file__).resolve().parents[1]


def _make_tower_app(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    (tmp_path / ".env").write_text("", encoding="utf-8")
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "memory").mkdir(exist_ok=True)
    (tmp_path / "skills").mkdir(exist_ok=True)
    from tower.app import create_tower

    mem = SimpleNamespace(
        memory_dir=tmp_path / "memory",
        config_dir=tmp_path / "config",
        skills_dir=tmp_path / "skills",
        palace=None,
    )
    agent = SimpleNamespace(memory=mem, channels=None)
    return create_tower(agent=agent, scheduler=None)


# ── 1. POST /api/approval/<id> requires per-boot APPROVAL_TOKEN ──────────────

def test_approval_post_requires_valid_approval_token(tmp_path, monkeypatch):
    from harness import ui_approval

    app = _make_tower_app(tmp_path, monkeypatch)
    token = app.config.get("APPROVAL_TOKEN")
    assert token and len(token) >= 24, "Expected per-boot APPROVAL_TOKEN in app.config"
    assert token != app.config.get("REVEAL_TOKEN"), (
        "APPROVAL_TOKEN must be distinct from REVEAL_TOKEN (least privilege)"
    )

    loop = asyncio.new_event_loop()
    try:
        aid = "wave1b0001"
        fut = loop.create_future()
        ui_approval._pending[aid] = {
            "command": "rm -rf /tmp/demo",
            "tier": "red",
            "reason": "test",
            "fut": fut,
            "loop": loop,
            "ts": 0.0,
            "seen": False,
            "timeout_minutes": 30,
        }
        client = app.test_client()

        # Missing token -> 403, gate stays pending
        r_missing = client.post(f"/api/approval/{aid}", json={"allow": True})
        assert r_missing.status_code == 403
        assert not fut.done()

        # Wrong token -> 403
        r_wrong = client.post(
            f"/api/approval/{aid}",
            json={"allow": True},
            headers={"X-Aedelgard-Approval-Token": "wrong-token"},
        )
        assert r_wrong.status_code == 403
        assert not fut.done()

        # Reveal token is NOT accepted as approval token -> 403
        r_reveal = client.post(
            f"/api/approval/{aid}",
            json={"allow": True},
            headers={"X-Aedelgard-Approval-Token": app.config["REVEAL_TOKEN"]},
        )
        assert r_reveal.status_code == 403
        assert not fut.done()

        # Non-ASCII header must return 403, not 500
        r_non_ascii = client.post(
            f"/api/approval/{aid}",
            json={"allow": True},
            headers={"X-Aedelgard-Approval-Token": "tok\u00e9mon"},
        )
        assert r_non_ascii.status_code == 403
        assert not fut.done()

        # Cross-site Sec-Fetch-Site with valid token -> 403
        r_cross = client.post(
            f"/api/approval/{aid}",
            json={"allow": True},
            headers={
                "X-Aedelgard-Approval-Token": token,
                "Sec-Fetch-Site": "cross-site",
            },
        )
        assert r_cross.status_code == 403
        assert not fut.done()

        # Non-loopback remote_addr with valid token -> 403
        r_remote = client.post(
            f"/api/approval/{aid}",
            json={"allow": True},
            headers={"X-Aedelgard-Approval-Token": token},
            environ_base={"REMOTE_ADDR": "192.0.2.55"},
        )
        assert r_remote.status_code == 403
        assert not fut.done()

        # Valid loopback + valid APPROVAL_TOKEN -> 200 and resolves gate
        r_ok = client.post(
            f"/api/approval/{aid}",
            json={"allow": False},
            headers={"X-Aedelgard-Approval-Token": token},
        )
        assert r_ok.status_code == 200
        assert r_ok.get_json() == {"status": "ok", "allow": False}
        assert loop.run_until_complete(asyncio.wait_for(fut, timeout=1.0)) is False
    finally:
        ui_approval._pending.pop("wave1b0001", None)
        loop.close()


# ── 2. APPROVAL_TOKEN scoped strictly to chat pages, never in JSON APIs ─────

def test_approval_token_scoped_to_chat_pages_only(tmp_path, monkeypatch):
    app = _make_tower_app(tmp_path, monkeypatch)
    token = app.config.get("APPROVAL_TOKEN")
    assert token and len(token) >= 24

    for allowed_path in ("/", "/chat"):
        with app.test_request_context(allowed_path):
            rendered = render_template_string("{{ approval_token }}")
            assert rendered == token, f"Expected approval_token on {allowed_path}"

    for other_path in ("/keys", "/key", "/palace", "/media", "/scars", "/backup", "/setup", "/guide"):
        with app.test_request_context(other_path):
            rendered = render_template_string("{{ approval_token }}")
            assert token not in rendered, f"approval_token leaked into context on {other_path}"

    client = app.test_client()
    for api_path in ("/api/approvals", "/api/keychain", "/healthz"):
        r = client.get(api_path)
        assert token not in r.get_data(as_text=True), f"approval_token leaked in {api_path}"


# ── 3. Honest attribution in POST /api/scars/retire ─────────────────────────

def test_scars_retire_honest_attribution(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "memory").mkdir(exist_ok=True)
    scars_file = tmp_path / "config" / "SCARS.md"
    scars_file.write_text(
        "# SCARS\n\n<!-- scars:begin -->\n"
        "- [S001 | promoted 2026-11-01] first scar -> check one\n"
        "- [S002 | promoted 2026-11-02] second scar -> check two\n"
        "<!-- scars:end -->\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AEDELGARD_SCARS_FILE", str(scars_file))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(tmp_path / "memory"))

    app = _make_tower_app(tmp_path, monkeypatch)
    client = app.test_client()
    token = app.config.setdefault("APPROVAL_TOKEN", "wave1b-test-approval-token-000001")

    # Unauthenticated local request must NOT claim "by the human"
    r_unauth = client.post("/api/scars/retire", json={"id": "S001", "reason": "automated cleanup"})
    assert r_unauth.status_code == 200
    log_after_unauth = "".join(
        p.read_text(encoding="utf-8") for p in (tmp_path / "memory").glob("*.md")
    )
    s1_line = next(l for l in log_after_unauth.splitlines() if "SCAR RETIRED [S001]" in l)
    assert "by the human" not in s1_line, f"Unauthenticated POST falsely claimed human: {s1_line}"
    assert "unauthenticated" in s1_line.lower(), f"Expected honest unauthenticated note: {s1_line}"

    # Authenticated interactive Tower session request logs "by the human, via Tower > Mind"
    r_auth = client.post(
        "/api/scars/retire",
        json={"id": "S002", "reason": "confirmed done"},
        headers={"X-Aedelgard-Approval-Token": token},
    )
    assert r_auth.status_code == 200
    log_after_auth = "".join(
        p.read_text(encoding="utf-8") for p in (tmp_path / "memory").glob("*.md")
    )
    s2_line = next(l for l in log_after_auth.splitlines() if "SCAR RETIRED [S002]" in l)
    assert "by the human, via Tower > Mind" in s2_line


# ── 5. signal-skills.js sends X-Aedelgard-Approval-Token ────────────────────

def test_signal_skills_js_forwards_approval_token():
    src = (ROOT / "tower" / "static" / "signal-skills.js").read_text(encoding="utf-8")
    assert "ae-approval-token" in src
    assert "X-Aedelgard-Approval-Token" in src
