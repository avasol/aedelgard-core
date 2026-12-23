"""Turns the Tower did not start (drone reviews, wakes, Discord) stream their trail.

harness/live_turns.py copies every foreground turn's progress events, found
through a context variable, unless a Tower send already streams the turn or the
turn is a background rhythm. tower/live_turn_routes.py serves them; the page
draws them with static/signal-live-turns.js.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from flask import Flask
from jinja2 import Template

import _assets
from harness import live_turns
from harness.agent import _emit_progress
from tower.live_turn_routes import register_live_turns

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _clean():
    live_turns._turns.clear(); live_turns._claimed.clear()
    yield
    live_turns._turns.clear(); live_turns._claimed.clear()


def _turn(turn_id, channel, events):
    async def run():
        tok = live_turns.begin(turn_id, channel)
        try:
            for ev in events:
                await _emit_progress(None, **ev)   # a scheduler turn: no pipe a person sees
            return live_turns.live()
        finally:
            live_turns.end(turn_id, tok)
    return asyncio.run(run())


def test_a_drone_review_turn_is_live_while_it_runs_and_ends_after():
    during = _turn("t-d", "drone", [{"type": "tool_start", "name": "run_shell", "input": "{}"}])
    assert during == [{"turn_id": "t-d", "channel": "drone"}]
    assert live_turns.live() == []
    events, ended = live_turns.events_since("t-d", 0)
    assert ended and events == [{"type": "tool_start", "name": "run_shell", "input": "{}"}]


def test_background_heartbeat_and_claimed_turns_are_left_out():
    assert _turn("t-s", "steward", [{"type": "text", "text": "x"}]) == []
    assert _turn("t-h", "heartbeat", [{"type": "tool_start", "name": "run_shell", "input": "{}"}]) == []
    assert live_turns.events_since("t-h", 0) == (None, True)
    live_turns.claim("t-tower")
    assert _turn("t-tower", "tower", [{"type": "text", "text": "x"}]) == []


def test_no_turn_no_copy():
    asyncio.run(_emit_progress(None, type="text", text="outside any turn"))
    assert live_turns._turns == {}


def test_routes_list_and_stream_a_turn_to_its_end():
    app = Flask(__name__); register_live_turns(app)
    _turn("t-d", "drone", [{"type": "text", "text": "a"}, {"type": "tool_done", "name": "x", "result": "ok"}])
    c = app.test_client()
    assert c.get("/api/chat/live").get_json() == {"turns": []}
    body = c.get("/api/chat/live/events?turn=t-d").get_data(as_text=True)
    evs = [json.loads(l[6:]) for l in body.splitlines() if l.startswith("data: ")]
    assert [e["type"] for e in evs] == ["text", "tool_done", "stream_ended"]
    unknown = c.get("/api/chat/live/events?turn=nope").get_data(as_text=True)
    assert "stream_ended" in unknown


def test_agent_respond_opens_and_closes_the_live_turn():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    assert "_live_turns.begin(turn_id, channel_id)" in src
    assert "_live_turns.end(turn_id, _live)" in src
    assert "_live_turns.publish(event)" in src


sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright


def test_page_draws_a_turn_it_did_not_start_then_hands_over_to_history():
    html = Template((ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")).render(
        body_version="1.30.12-mind", shell_version="0.28.1",
        signal_scripts=["signal-bar.js", "signal-live-turns.js"])
    state = {"live": [{"turn_id": "t-d", "channel": "drone"}], "history": 0}

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/chat/live":
            return r.fulfill(content_type="application/json", body=json.dumps({"turns": state["live"]}))
        if path == "/api/history":
            state["history"] += 1
            return r.fulfill(content_type="application/json", body=json.dumps({"history": []}))
        if path == "/api/chat/active":
            return r.fulfill(content_type="application/json", body=json.dumps({"turn_id": None, "alive": False}))
        return r.fulfill(content_type="application/json", body="{}")

    fake_es = ("window.streams=[];window.EventSource=class{constructor(u){this.url=u;"
               "this.readyState=1;streams.push(this);}close(){this.readyState=2;}};"
               "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
    emit = """(evs) => { const es = window.streams.find(s => s.url.includes('/api/chat/live/events?turn=t-d'));
      for (const ev of evs) es.onmessage({ data: JSON.stringify(ev) }); }"""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script(fake_es)
            page.route("**/*", route)
            page.goto("http://body.test/chat")
            page.wait_for_function("window.streams.some(s => s.url.includes('/api/chat/live/events?turn=t-d'))",
                                   timeout=5000)
            page.evaluate(emit, [{"type": "text", "text": "Reviewing the convoy."},
                                 {"type": "tool_start", "name": "run_shell", "input": "{}"},
                                 {"type": "tool_done", "name": "run_shell", "result": "ok"},
                                 {"type": "tool_start", "name": "read_file", "input": "{}"}])
            assert page.locator("#thread .msg .steps details.step").count() == 2
            assert "Reviewing the convoy." in page.inner_text("#thread .msg:last-child")
            assert page.text_content("#thread .msg:last-child .live-turn-label") == "Drone review \u00b7 live"
            # history painted after the bubble (a page loaded mid-turn) must not bury it
            page.evaluate("() => { const m = document.createElement('div'); m.className = 'msg user';"
                          " m.textContent = 'later'; document.getElementById('thread').appendChild(m); }")
            page.wait_for_timeout(100)
            assert page.locator("#thread .msg:last-child .live-turn-label").count() == 1
            # a reader who scrolled up with the wheel stays where they are
            page.evaluate("() => { const t = document.getElementById('thread'); for (let i = 0; i < 40; i++) {"
                          " const m = document.createElement('div'); m.className = 'msg user'; m.style.height = '80px';"
                          " t.insertBefore(m, t.firstChild); } }")
            page.mouse.move(700, 300); page.mouse.wheel(0, -2000); page.wait_for_timeout(300)
            top = page.evaluate("document.getElementById('scroll').scrollTop")
            page.evaluate(emit, [{"type": "tool_done", "name": "read_file", "result": "ok"}])
            assert page.evaluate("document.getElementById('scroll').scrollTop") == top
            # the poll must not open the same turn twice
            page.wait_for_timeout(3300)
            assert sum(1 for _ in page.evaluate("window.streams.filter(s => s.url.includes('turn=t-d'))")) == 1
            before = state["history"]
            page.evaluate(emit, [{"type": "stream_ended"}])
            assert page.locator("#thread .live-turn-label").count() == 0
            page.wait_for_timeout(500)
            assert state["history"] > before   # history paints the finished reply
            assert errors == []
        finally:
            browser.close()
