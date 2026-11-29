"""THE PUSHES ARRIVE, part two: with REAL turn tags.

The server tags every history item of a turn with meta.turn (user line, tool
cascade, final reply). The first fix (drone c71ec3b51489) guessed the streamed
reply is always the LAST history item, because the first fixture carried no
turn tags (my spec's fault). That guess swallows a push that lands AFTER the
reply is stored but before the 'done' reconcile. With turn tags, the rule is
simple: at 'done', paint every item past the ledger whose turn is not this
turn; skip this turn's items (the stream already shows them).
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

    hist = [_item("user", "hello", ts(), "t0"), _item("assistant", "hi there", ts(), "t0")]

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
            if scenario == "cascade":
                hist.append(_item("assistant", "PUSHED-MIDTURN", ts()))
            return r.fulfill(content_type="application/json",
                             body=json.dumps({"turn_id": "t1"}))
        if path == "/api/chat/events":
            if scenario == "cascade":
                hist.append(_item("assistant", "CASCADE-STEP-A", ts(), "t1"))
                hist.append(_item("assistant", "CASCADE-STEP-B", ts(), "t1"))
            hist.append(_item("assistant", "TURN-REPLY", ts(), "t1"))
            if scenario == "after_reply":
                hist.append(_item("assistant", "PUSHED-AFTER-REPLY", ts()))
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


def test_push_landing_after_the_reply_is_not_swallowed():
    text, errors = _run("after_reply")
    assert "PUSHED-AFTER-REPLY" in text, "a push stored after the turn's reply was swallowed"
    assert text.count("TURN-REPLY") == 1
    assert not errors


def test_tool_cascade_is_not_repainted_but_push_is():
    text, errors = _run("cascade")
    assert "PUSHED-MIDTURN" in text
    assert "CASCADE-STEP-A" not in text and "CASCADE-STEP-B" not in text, \
        "this turn's tool cascade was repainted behind the streamed bubble"
    assert text.count("TURN-REPLY") == 1
    assert text.count("go") >= 1 and text.count("PUSHED-MIDTURN") == 1
    assert not errors
