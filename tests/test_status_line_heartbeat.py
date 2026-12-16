"""HEARTBEAT & WAKE IN THE STATUS LINE — /api/activity + #slWhose.

When the mind arms a scheduler heartbeat (e.g. watching a background task) or a
one-shot wake, /api/activity reports `heartbeat` and `pending_wake` from the
scheduler's in-memory state (zero disk IO), and the Tower status line (#slWhose)
shows a live ticking countdown ("Watching — next check in M:SS") or "Wake armed"
with a green pulse dot (`watching` class) instead of lying with "Nothing waiting".
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import pytest
from jinja2 import Template

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tower.app import create_tower  # noqa: E402


class _FakeScheduler:
    def __init__(self, *, hb_enabled=False, hb_interval=10, hb_started_at=None,
                 hb_prompt=None, pending_wake=None, wake_firing=False):
        self.heartbeat_enabled = hb_enabled
        self.heartbeat_interval = hb_interval
        self.heartbeat_started_at = hb_started_at
        self.heartbeat_prompt = hb_prompt
        self.pending_wake = pending_wake
        self._wake_firing = wake_firing

    def _wake_pending(self):
        return bool(self.pending_wake) and not self._wake_firing


def test_api_activity_includes_heartbeat_and_pending_wake_defaults():
    """With no scheduler, /api/activity still returns heartbeat and pending_wake."""
    client = create_tower(agent=None, scheduler=None).test_client()
    d = client.get("/api/activity").get_json()
    assert "heartbeat" in d and "pending_wake" in d
    assert d["heartbeat"] == {
        "enabled": False,
        "interval": 0,
        "started_at": None,
        "topic": None,
    }
    assert d["pending_wake"] is False


def test_api_activity_reports_armed_heartbeat_and_wake():
    """When scheduler has an armed heartbeat or pending wake, /api/activity reflects it."""
    t0 = 1762696800.0
    sched = _FakeScheduler(
        hb_enabled=True,
        hb_interval=10,
        hb_started_at=t0,
        hb_prompt="[SYSTEM:HEARTBEAT:PALACE_REPAIR] check repair",
        pending_wake="[SYSTEM:WAKE:MIND_RELEASE] resume",
        wake_firing=False,
    )
    client = create_tower(agent=None, scheduler=sched).test_client()
    d = client.get("/api/activity").get_json()
    assert d["heartbeat"] == {
        "enabled": True,
        "interval": 10,
        "started_at": t0,
        "topic": "PALACE_REPAIR",
        "next_in": None,   # no loop clock on this fake (heartbeat_schedule.next_fire_in)
    }
    assert d["pending_wake"] is True


def test_api_activity_wake_firing_is_not_pending_and_broken_scheduler_degrades():
    """A firing wake reports pending_wake=False; a raising scheduler degrades cleanly."""
    sched_firing = _FakeScheduler(pending_wake="[SYSTEM:WAKE:T] x", wake_firing=True)
    d1 = create_tower(agent=None, scheduler=sched_firing).test_client().get("/api/activity").get_json()
    assert d1["pending_wake"] is False

    class _BoomSched:
        @property
        def heartbeat_enabled(self):
            raise RuntimeError("boom")

        def _wake_pending(self):
            raise RuntimeError("boom")

    r2 = create_tower(agent=None, scheduler=_BoomSched()).test_client().get("/api/activity")
    assert r2.status_code == 200
    d2 = r2.get_json()
    assert d2["heartbeat"] == {"enabled": False, "interval": 0, "started_at": None, "topic": None}
    assert d2["pending_wake"] is False


def test_chat_template_removes_broken_hbpill_and_styles_slwhose_watching():
    """#hbPill{position:absolute} is gone and #slWhose.watching has a green pulse dot."""
    html = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert "#hbPill{position:absolute}" not in html
    assert 'id="hbPill"' not in html
    assert re.search(r"#statusLine\s+#slWhose\.watching", html), (
        "expected #statusLine #slWhose.watching style rule")


def test_browser_status_line_shows_live_heartbeat_countdown_and_wake():
    """In real Chromium, /api/activity with heartbeat or pending_wake drives #slWhose."""
    import _assets
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

    html = Template((ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")).render(
        body_version="t", shell_version="")

    now_s = time.time()
    # Started 125 seconds ago on a 10-minute (600s) interval -> ~475s (7:55) remaining
    state = {
        "brain_busy": False,
        "drone_running": 0,
        "drone_waiting": 0,
        "next_action": {"state": "ready", "owner": "none", "counts": {}},
        "heartbeat": {
            "enabled": True,
            "interval": 10,
            "started_at": now_s - 125.0,
            "topic": "PALACE_REPAIR",
        },
        "pending_wake": False,
    }

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path == "/":
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/activity":
            hb = state["heartbeat"]
            if hb.get("enabled") and hb.get("started_at"):
                # The server's own clock (heartbeat_schedule.next_fire_in): seconds left, falling.
                hb["next_in"] = round(600.0 - (time.time() - hb["started_at"]) % 600.0, 1)
            return r.fulfill(content_type="application/json", body=json.dumps(state))
        if path == "/api/drone":
            return r.fulfill(content_type="application/json",
                             body=json.dumps({"selected": {"id": "flash", "model": "deepseek-flash"}}))
        if path == "/api/model":
            return r.fulfill(content_type="application/json", body=json.dumps(
                {"current": "claude-test", "provider": "anthropic",
                 "models": [{"id": "claude-test", "label": "Claude Test"}]}))
        payload = {"history": []} if path == "/api/history" else {}
        return r.fulfill(content_type="application/json", body=json.dumps(payload))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.add_init_script(
                "window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}"
                "close(){this.readyState=2;}};EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
            )
            page.route("**/*", route)
            page.goto("http://body.test/")
            page.wait_for_function(
                "() => { const el = document.getElementById('slWhose'); "
                "return !!el && el.classList.contains('watching') "
                "&& /^Watching \\u2014 next check in \\d+:\\d{2}$/.test(el.textContent); }",
                timeout=10000,
            )
            sl1 = page.evaluate("""() => {
                const el = document.getElementById('slWhose');
                return {text: el.textContent, watching: el.classList.contains('watching')};
            }""")
            assert sl1["watching"] is True, sl1
            assert re.match(r"^Watching \u2014 next check in \d+:\d{2}$", sl1["text"]), sl1

            # Confirm the client-side 1s ticker counts down (condition-based wait, load-safe)
            page.wait_for_function(
                "(prev) => { const el = document.getElementById('slWhose'); "
                "return !!el && /^Watching \\u2014 next check in \\d+:\\d{2}$/.test(el.textContent) "
                "&& el.textContent !== prev; }",
                arg=sl1["text"],
                timeout=10000,
            )
            sl2 = page.evaluate("() => document.getElementById('slWhose').textContent")
            assert re.match(r"^Watching \u2014 next check in \d+:\d{2}$", sl2), sl2
            assert sl2 != sl1["text"], (sl1["text"], sl2)

            # Switch to pending_wake (heartbeat off) and trigger loadActivity()
            state["heartbeat"] = {"enabled": False, "interval": 10, "started_at": None, "topic": None}
            state["pending_wake"] = True
            page.evaluate("() => window.dispatchEvent(new Event('online'))")
            page.wait_for_function(
                "() => { const el = document.getElementById('slWhose'); "
                "return !!el && el.textContent === 'Wake armed' && el.classList.contains('watching'); }",
                timeout=10000,
            )
            sl3 = page.evaluate("""() => {
                const el = document.getElementById('slWhose');
                return {text: el.textContent, watching: el.classList.contains('watching')};
            }""")
            assert sl3 == {"text": "Wake armed", "watching": True}, sl3

            # Disarm everything -> returns to "Nothing waiting" and removes .watching
            state["pending_wake"] = False
            page.evaluate("() => window.dispatchEvent(new Event('online'))")
            page.wait_for_function(
                "() => { const el = document.getElementById('slWhose'); "
                "return !!el && el.textContent === 'Nothing waiting' && !el.classList.contains('watching'); }",
                timeout=10000,
            )
            sl4 = page.evaluate("""() => {
                const el = document.getElementById('slWhose');
                return {text: el.textContent, watching: el.classList.contains('watching')};
            }""")
            assert sl4 == {"text": "Nothing waiting", "watching": False}, sl4
        finally:
            browser.close()
