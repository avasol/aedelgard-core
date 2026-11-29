"""THE PILLS in a real Tower page (docs/SPEC_pills.md P4, round 2).

Round 1 shipped parsePills/renderPills outside the scope that owns md(), so
every live reply threw "md is not defined"; the static tests could not see it.
These run the real template in chromium.
"""
import json
from pathlib import Path

import pytest
from jinja2 import Template

import _assets


sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PILL_REPLY = "Pick one.\n\n[[options: Release | Fix]]"


def _page_run(history, active=None, after=None):
    html = Template((ROOT / "tower/templates/chat.html").read_text()).render(
        body_version="t", shell_version="")
    state = active or {"alive": False}
    errors = []

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path == "/":
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/history":
            payload = {"history": history}
        elif path == "/api/chat/active":
            payload = state
        else:
            payload = {}
        return r.fulfill(content_type="application/json", body=json.dumps(payload))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script('''window.streams=[]; window.EventSource=class {
              constructor(url){this.url=url;this.readyState=1;streams.push(this);}
              close(){this.readyState=2;}
            }; EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route("**/*", route)
            page.goto("http://body.test/")
            page.wait_for_timeout(400)
            result = after(page, state) if after else None
            pills = page.evaluate(
                "Array.from(document.querySelectorAll('.pills .pill')).map(b=>b.textContent)")
            text = page.evaluate("document.getElementById('thread').innerText")
            return pills, text, errors, result
        finally:
            browser.close()


def test_history_ending_on_a_pill_reply_shows_buttons():
    pills, text, errors, _ = _page_run(
        [{"role": "user", "text": "hi"}, {"role": "assistant", "text": PILL_REPLY}])
    assert pills == ["Release", "Fix"]
    assert "Pick one." in text
    assert "[[options" not in text
    assert errors == []


def test_history_ending_on_a_user_message_shows_no_buttons():
    pills, text, errors, _ = _page_run(
        [{"role": "assistant", "text": PILL_REPLY}, {"role": "user", "text": "Fix"}])
    assert pills == []
    assert "[[options" not in text
    assert errors == []


def _live_done(reply):
    def after(page, state):
        state.update(alive=True, turn_id="live-a")
        page.evaluate("window.dispatchEvent(new Event('online'))")
        page.wait_for_function(
            "streams.filter(s=>s.url.includes('/api/chat/events')).length===1")
        payload = json.dumps(json.dumps({"type": "done", "text": reply}))
        page.evaluate("streams.find(s=>s.url.includes('/api/chat/events'))"
                      ".onmessage({data:" + payload + "})")
        page.wait_for_timeout(200)
    return after


def test_live_reply_with_pills_renders_without_errors():
    pills, text, errors, _ = _page_run([], after=_live_done(PILL_REPLY))
    assert errors == []
    assert pills == ["Release", "Fix"]
    assert "Pick one." in text
    assert "[[options" not in text


def test_reply_that_is_only_a_pill_line_has_no_placeholder():
    pills, text, errors, _ = _page_run([], after=_live_done("[[options: Go]]"))
    assert errors == []
    assert pills == ["Go"]
    assert "(no response)" not in text


def test_tapping_a_pill_sends_the_label_and_retires_buttons():
    sent = []

    def after(page, state):
        page.route("**/api/chat/send", lambda r: (
            sent.append(json.loads(r.request.post_data or "{}")),
            r.fulfill(content_type="application/json",
                      body=json.dumps({"turn_id": "t2"}))))
        page.locator(".pills .pill", has_text="Fix").click()
        page.wait_for_timeout(300)

    pills, _, errors, _ = _page_run(
        [{"role": "assistant", "text": PILL_REPLY}], after=after)
    assert errors == []
    assert sent and sent[0].get("message") == "Fix"
    assert pills == []
