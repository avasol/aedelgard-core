"""THE PUSHES ARRIVE: messages the mind posts on its own (drone bell, wake,
scheduler routines) must appear in an open Tower chat without a reload.

Field wound 2026-10-14: two unprompted reports were in /api/history but never
appeared on the keeper's open page. Reproduced: a message that lands in history
WHILE a turn is streaming is skipped forever, because the page re-counts the
server history at 'done' and jumps its paint ledger past the pushed item.
The fix must not reintroduce duplicates of the streamed reply ('she asked twice').
"""
import json
import time
from pathlib import Path

import _assets

import pytest


sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
jinja2 = pytest.importorskip("jinja2")

ROOT = Path(__file__).resolve().parents[1]


def _item(role, text, ts, turn=None):
    # The server tags every item of a turn with meta.turn (tower/app.py);
    # pushes from outside a turn carry none. Fixtures must carry that shape.
    h = {"role": role, "text": text, "display_text": text, "ts": ts}
    if turn:
        h["turn"] = turn
    return h


def _run(scenario):
    html = jinja2.Template((ROOT / "tower/templates/chat.html").read_text()).render(
        body_version="t", shell_version="")
    clock = [0]

    def ts():
        clock[0] += 1
        return f"2026-10-14T16:00:{clock[0]:02d}+00:00"

    hist = [_item("user", "hello", ts()), _item("assistant", "hi there", ts())]

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/history":
            return r.fulfill(content_type="application/json",
                             body=json.dumps({"history": hist}))
        if path == "/api/chat/send":
            body = json.loads(r.request.post_data or "{}")
            hist.append(_item("user", body.get("message", ""), ts(), "t1"))
            if scenario == "midturn":
                hist.append(_item("assistant", "PUSHED-MIDTURN", ts()))
            return r.fulfill(content_type="application/json",
                             body=json.dumps({"turn_id": "t1"}))
        if path == "/api/chat/events":
            hist.append(_item("assistant", "TURN-REPLY", ts(), "t1"))
            ev = {"type": "done", "text": "TURN-REPLY", "display_text": "TURN-REPLY"}
            return r.fulfill(status=200, headers={"Content-Type": "text/event-stream"},
                             body="data: " + json.dumps(ev) + "\n\n")
        return r.fulfill(content_type="application/json", body="{}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/*", route)
            page.goto("http://body.test/chat")
            page.wait_for_function("document.body.innerText.includes('hi there')",
                                   timeout=10000)
            if scenario == "idle":
                hist.append(_item("assistant", "PUSHED-IDLE", ts()))
            else:
                page.fill("#input", "go")
                page.click("#send")
                page.wait_for_function(
                    "document.body.innerText.includes('TURN-REPLY')", timeout=10000)
            time.sleep(7)  # longer than one 5s history poll
            text = page.inner_text("#thread") if page.locator("#thread").count() \
                else page.inner_text("body")
            return text, errors
        finally:
            browser.close()


def test_idle_push_appears_without_reload():
    text, errors = _run("idle")
    assert "PUSHED-IDLE" in text
    assert not errors


def test_push_landing_mid_turn_appears_after_the_turn():
    text, errors = _run("midturn")
    assert "PUSHED-MIDTURN" in text, "a message pushed during a turn was swallowed"
    assert not errors


def test_streamed_reply_is_not_painted_twice():
    text, _ = _run("midturn")
    assert text.count("TURN-REPLY") == 1, "the streamed reply was repainted as a duplicate"
    assert text.count("PUSHED-MIDTURN") <= 1
