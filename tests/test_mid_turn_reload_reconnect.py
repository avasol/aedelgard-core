"""Regression tests for mid-turn /chat reload DOM ordering, multi-subscriber SSE replay,
and honest Native window LOADED URL logging (diagnosed 2026-11-12)."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from jinja2 import Template

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def test_browser_mid_turn_page_load_renders_discovered_reply_at_bottom_of_thread():
    """When /chat loads while a turn is already in flight, /api/chat/active is fast
    while /api/history is slower (reading 14 days of journal). The discovered turn's
    assistant bubble must still appear at the BOTTOM of #thread (below the user's
    latest message), never stranded as child #0 above history."""
    html = Template((ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")).render(
        body_version="1.28.80-mind", shell_version="0.28.1"
    )
    errors: list[str] = []

    hist = [
        {"role": "user", "text": "Earlier question 1", "display_text": "Earlier question 1", "ts": "2026-11-12T15:00:01+00:00", "turn": "t-0"},
        {"role": "assistant", "text": "Earlier answer 1", "display_text": "Earlier answer 1", "display_body": "Earlier answer 1", "ts": "2026-11-12T15:00:05+00:00", "turn": "t-0"},
        {"role": "user", "text": "16:02 user prompt awaiting reply", "display_text": "16:02 user prompt awaiting reply", "ts": "2026-11-12T15:02:10+00:00", "turn": "t-live"},
    ]

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/chat/active":
            # Immediate response before /api/history finishes
            return r.fulfill(
                content_type="application/json",
                body=json.dumps({"turn_id": "t-live", "alive": True}),
            )
        if path == "/api/history":
            # Simulate slower 14-day journal read
            time.sleep(0.25)
            return r.fulfill(
                content_type="application/json",
                body=json.dumps({"history": hist}),
            )
        return r.fulfill(content_type="application/json", body="{}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 900})
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            init = (
                "window.streams=[];window.EventSource=class{constructor(u){this.url=u;"
                "this.readyState=1;streams.push(this);}close(){this.readyState=2;}};"
                "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
            )
            page.add_init_script(init)
            page.route("**/*", route)
            page.goto("http://body.test/chat")

            # Wait for both history and the reconnected EventSource for t-live
            page.wait_for_function(
                "document.body.innerText.includes('16:02 user prompt awaiting reply') && "
                "window.streams.some(s => s.url.includes('/api/chat/events?turn=t-live'))",
                timeout=5000,
            )

            # Now emit the 'done' event on the t-live EventSource
            done_ev = {
                "type": "done",
                "text": "2473-char reply from live turn landed cleanly.",
                "display_text": "2473-char reply from live turn landed cleanly.",
                "display_body": "2473-char reply from live turn landed cleanly.",
                "actions": 3,
            }
            page.evaluate(
                """(ev) => {
                    const es = window.streams.find(s => s.url.includes('/api/chat/events?turn=t-live'));
                    if (es && es.onmessage) {
                        es.onmessage({ data: JSON.stringify(ev) });
                    }
                }""",
                done_ev,
            )
            page.wait_for_timeout(200)

            # Verify ordering of .msg bubbles inside #thread:
            # The last .msg in #thread MUST be the assistant reply for t-live, directly after '16:02 user prompt awaiting reply'.
            msgs = page.evaluate(
                """() => [...document.querySelectorAll('#thread .msg')].map(el => el.innerText.trim())"""
            )
            assert len(msgs) == 4, f"Expected 4 messages in #thread, got {len(msgs)}: {msgs}"
            assert "16:02 user prompt awaiting reply" in msgs[-2], f"Second-to-last msg should be 16:02 prompt, got: {msgs}"
            assert "2473-char reply from live turn landed cleanly." in msgs[-1], (
                f"Last msg in #thread must be the live turn reply (not stranded at child #0): {msgs}"
            )
            assert errors == []
        finally:
            browser.close()


def test_sse_chat_events_replays_to_multiple_reconnect_subscribers(tmp_path, monkeypatch):
    """When /chat reloads mid-turn and opens a second /api/chat/events?turn=<id>
    connection, both connections must receive all events (including 'done') without
    the first connection stealing events from the second."""
    from tower.app import create_tower

    monkeypatch.setenv("AEDELGARD_DATA_ROOT", str(tmp_path))
    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()

    try:
        agent = MagicMock(conversations={})
        agent.last_usage = {"input": 10, "output": 20}
        agent._running_turns = set()

        async def fake_respond(message, channel_id="tower", progress=None, turn_id=None):
            if progress:
                progress({"type": "text", "text": "step 1"})
                progress({"type": "tool_start", "name": "run_shell", "input": "{}"})
                progress({"type": "tool_done", "name": "run_shell", "result": "ok"})
            return "final answer after reload"

        agent.respond = fake_respond
        scheduler = MagicMock()
        scheduler._loop = loop

        app = create_tower(agent=agent, scheduler=scheduler)
        client1 = app.test_client()
        client2 = app.test_client()

        r = client1.post("/api/chat/send", json={"message": "run long turn"})
        assert r.status_code == 200
        turn_id = r.get_json()["turn_id"]

        # Wait briefly for the async turn to emit its events
        time.sleep(0.15)

        # Subscriber 1 (initial page load) reads /api/chat/events
        resp1 = client1.get(f"/api/chat/events?turn={turn_id}")
        evs1 = [
            json.loads(line[6:])
            for line in resp1.get_data(as_text=True).splitlines()
            if line.startswith("data: ")
        ]
        # Subscriber 2 (mid-turn reloaded page) also reads /api/chat/events for the same turn
        resp2 = client2.get(f"/api/chat/events?turn={turn_id}")
        evs2 = [
            json.loads(line[6:])
            for line in resp2.get_data(as_text=True).splitlines()
            if line.startswith("data: ")
        ]

        assert [e["type"] for e in evs1] == ["text", "tool_start", "tool_done", "done"]
        assert [e["type"] for e in evs2] == ["text", "tool_start", "tool_done", "done"]
        assert evs2[-1]["text"] == "final answer after reload"
    finally:
        loop.call_soon_threadsafe(loop.stop)
        t.join(timeout=5)


def test_body_launch_loaded_event_logs_win_get_current_url():
    """packaging/common/body_launch.py must log win.get_current_url() (falling back
    to url) in win.events.loaded so body.log shows the actual URL loaded."""
    src = (ROOT / "packaging" / "common" / "body_launch.py").read_text(encoding="utf-8")
    assert "Native window LOADED: %s" in src
    assert "get_current_url" in src, (
        "win.events.loaded in body_launch.py must read win.get_current_url() instead of only logging the static startup url"
    )
