"""A turn the page rejoins (reload, tab back, dropped stream) keeps its tool trail.

The server replays every event of a live turn to a new subscriber, but the
rejoin handler (watchDiscoveredStream) drew only text and the final, so the
tool calls vanished after any break. And a repaired send stream must not draw
the replayed steps twice.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from jinja2 import Template

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
FAKE_ES = (
    "window.streams=[];window.EventSource=class{constructor(u){this.url=u;"
    "this.readyState=1;streams.push(this);}close(){this.readyState=2;}};"
    "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
)
TOOL_EVENTS = [
    {"type": "text", "text": "Looking first."},
    {"type": "tool_start", "name": "run_shell", "input": "{\"cmd\": \"ls\"}"},
    {"type": "tool_done", "name": "run_shell", "result": "a.txt"},
    {"type": "tool_start", "name": "read_file", "input": "{\"path\": \"a.txt\"}"},
]


def _page(p, active):
    html = Template((ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")).render(
        body_version="1.30.12-mind", shell_version="0.28.1")
    hist = [{"role": "user", "text": "do it", "display_text": "do it",
             "ts": "2026-12-22T20:27:00+00:00", "turn": "t-live"}]

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/chat/active":
            return r.fulfill(content_type="application/json", body=json.dumps(active()))
        if path == "/api/chat/send":
            return r.fulfill(content_type="application/json", body=json.dumps({"turn_id": "t-live"}))
        if path == "/api/history":
            return r.fulfill(content_type="application/json", body=json.dumps({"history": hist}))
        return r.fulfill(content_type="application/json", body="{}")

    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    page = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script(FAKE_ES)
    page.route("**/*", route)
    page.goto("http://body.test/chat")
    return browser, page, errors


EMIT = """([n, evs]) => { const es = window.streams.filter(s => s.url.includes('turn=t-live'))[n];
  for (const ev of evs) es.onmessage.call(es, { data: JSON.stringify(ev) }); }"""
STEPS = """() => [...document.querySelectorAll('#thread .msg .steps details.step')].map(
  d => [d.querySelector('summary').innerText, !!d.querySelector('.spin')])"""


def test_reloaded_page_draws_the_running_turns_tool_trail():
    with sync_playwright() as p:
        browser, page, errors = _page(p, lambda: {"turn_id": "t-live", "alive": True})
        try:
            page.wait_for_function("window.streams.some(s => s.url.includes('turn=t-live'))", timeout=5000)
            page.evaluate(EMIT, [0, TOOL_EVENTS])
            steps = page.evaluate(STEPS)
            assert len(steps) == 2, steps
            assert steps[0][1] is False and steps[1][1] is True, steps   # first sealed, second still running
            assert "Looking first." in page.inner_text("#thread .msg:last-child .steps")
            assert errors == []
        finally:
            browser.close()


def test_repaired_send_stream_does_not_draw_replayed_steps_twice():
    state = {"alive": False}
    with sync_playwright() as p:
        browser, page, errors = _page(p, lambda: {"turn_id": "t-live", "alive": True} if state["alive"]
                                      else {"turn_id": None, "alive": False})
        try:
            page.fill("#input", "do it")
            page.keyboard.press("Enter")
            page.wait_for_function("window.streams.some(s => s.url.includes('turn=t-live'))", timeout=5000)
            page.evaluate(EMIT, [0, TOOL_EVENTS[:3]])
            # the stream drops; the server is still running the turn and replays it all
            state["alive"] = True
            page.evaluate("() => { const es = window.streams.find(s => s.url.includes('turn=t-live'));"
                          " es.readyState = 2; es.onerror.call(es); }")
            page.wait_for_function("window.streams.filter(s => s.url.includes('turn=t-live')).length > 1",
                                   timeout=5000)
            page.evaluate(EMIT, [1, TOOL_EVENTS])
            steps = page.evaluate(STEPS)
            assert len(steps) == 2, steps
            assert page.inner_text("#thread .msg:last-child .steps").count("Looking first.") == 1
            assert errors == []
        finally:
            browser.close()
