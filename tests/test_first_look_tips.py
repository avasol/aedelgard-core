"""The first-look tips on the chat page (tower/static/signal-first-look.js).

Operator ruling, 2026-12-13: a new user lands in /chat and is introduced by bubbles,
not a next-next-next wizard. All tips show at once, each pointing at its
control (Heading, Brain, Drone, the cog for keys and repos, feedback to the
maintainer on Discord). Each closes on its own; "Close all tips" closes the
rest. The body arms them only for a new mind and keeps what was closed.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

from flask import Flask

from tower import first_run_routes

IDS = ["heading", "brain", "drone", "keys", "discord"]
SCRIPTS = {"signal_scripts": ["signal-bar.js", "signal-first-look.js"]}


def _client(tmp_path, monkeypatch, *, new_mind):
    monkeypatch.setattr(first_run_routes.mind_sync, "never_spoken_to", lambda root: new_mind)
    app = Flask(__name__)
    first_run_routes.register_first_run(app, SimpleNamespace(), tmp_path)
    return app.test_client()


def test_a_new_mind_is_armed_and_dismissals_are_kept(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch, new_mind=True)
    assert c.get("/api/first-run/tips").get_json() == {"armed": True, "dismissed": []}
    c.post("/api/first-run/tips", json={"dismiss": "brain"})
    c.post("/api/first-run/tips", json={"dismiss": "brain"})
    assert c.get("/api/first-run/tips").get_json() == {"armed": True, "dismissed": ["brain"]}
    assert c.post("/api/first-run/tips", json={"dismiss": 3}).status_code == 400
    c.post("/api/first-run/tips", json={"dismiss_all": True})
    assert c.get("/api/first-run/tips").get_json()["armed"] is False


def test_the_decision_is_made_once(tmp_path, monkeypatch):
    """Armed on the first ask; talking to the mind afterwards does not disarm
    the tips, and a mind with a life (an upgrade) is never armed."""
    c = _client(tmp_path, monkeypatch, new_mind=True)
    c.get("/api/first-run/tips")
    monkeypatch.setattr(first_run_routes.mind_sync, "never_spoken_to", lambda root: False)
    assert c.get("/api/first-run/tips").get_json()["armed"] is True
    old = _client(tmp_path / "old", monkeypatch, new_mind=False)
    assert old.get("/api/first-run/tips").get_json()["armed"] is False


def test_all_tips_show_at_once_and_close_one_at_a_time():
    from _tower_page import open_page

    posted = []

    def run(page):
        page.route("**/api/first-run/tips", lambda r: (
            posted.append(r.request.post_data) if r.request.method == "POST" else None,
            r.fulfill(content_type="application/json",
                      body='{"armed": true, "dismissed": ["heading"]}' if r.request.method == "GET" else "{}"))[1])
        page.reload()
        page.locator("#aeFirstLook").wait_for()
        shown = page.locator("#aeFirstLook .fl").evaluate_all("els => els.map(e => e.id)")
        # every tip not yet closed, all at once; the closed one stays closed
        assert shown == ["fl-" + i for i in IDS if i != "heading"]
        page.locator("#fl-brain .fl-x").click()
        assert page.locator("#fl-brain").count() == 0
        assert page.locator("#aeFirstLook .fl").count() == 3
        page.locator("#flCloseAll").click()
        assert page.locator("#aeFirstLook").count() == 0
        return shown

    shown, errors, _ = open_page(run, ctx=SCRIPTS)
    assert not errors
    assert any('"dismiss": "brain"' in (p or "") or '"dismiss":"brain"' in (p or "") for p in posted)
    assert any("dismiss_all" in (p or "") for p in posted)


def test_tips_point_at_their_controls_without_overlapping():
    from _tower_page import open_page

    def run(page):
        page.evaluate("window.AeFirstLookMount([])")
        boxes = page.locator("#aeFirstLook .fl:visible").evaluate_all(
            "els => els.map(e => { const r = e.getBoundingClientRect(); return [e.id, r.left, r.top, r.right, r.bottom]; })")
        return boxes

    boxes, errors, _ = open_page(run, ctx=SCRIPTS, api={"/api/first-run/tips": {"armed": False, "dismissed": []}})
    assert not errors
    assert len(boxes) >= 4
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            overlap = a[1] < b[3] and b[1] < a[3] and a[2] < b[4] and b[2] < a[4]
            assert not overlap, (a, b)
