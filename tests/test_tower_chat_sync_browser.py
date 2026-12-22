"""Tower Chat tab-focus sync, ID-keyed cursor, and pre-send unseen ordering.

Field wound 2026-12-21:
1. Returning to an idle backgrounded ``/chat`` tab triggered ``refreshAfterWake``,
   which skipped ``loadHistory(false)`` whenever ``busy === false`` — leaving
   missed background scheduler messages invisible until the throttled 5s
   interval caught up or the user reloaded.
2. Sending a message (or running a slash command) before the background poll
   caught up blindly executed ``renderedCount += 1``, permanently swallowing
   the first unseen server message and dumping the remaining unseen messages
   BELOW the user's send bubble and assistant reply.
3. ``/api/history`` serves a rolling 14-UTC-day window while the client gated
   updates on ``items.length > renderedCount`` — so when day -14 aged out at
   ``00:00 UTC``, ``items.length`` shrank below ``renderedCount`` and froze
   live polling until enough new messages arrived to exceed the old count.
"""
from __future__ import annotations

import json
from pathlib import Path

import _assets
import pytest

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
jinja2 = pytest.importorskip("jinja2")

ROOT = Path(__file__).resolve().parents[1]


def _item(item_id: str, role: str, text: str, ts: str, turn: str | None = None) -> dict:
    h = {
        "id": item_id,
        "role": role,
        "text": text,
        "display_text": text,
        "display_body": text,
        "ts": ts,
        "origin": "mind" if role == "assistant" else "user",
    }
    if turn:
        h["turn"] = turn
    return h


def _render_chat_html() -> str:
    return jinja2.Template(
        (ROOT / "tower/templates/chat.html").read_text(encoding="utf-8")
    ).render(body_version="t", shell_version="")


def test_idle_tab_visibility_wake_syncs_missed_scheduler_messages():
    html = _render_chat_html()
    hist = [
        _item("m1", "user", "hello", "2026-12-21T20:00:01+00:00", "t0"),
        _item("m2", "assistant", "hi there", "2026-12-21T20:00:02+00:00", "t0"),
    ]

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/history":
            return r.fulfill(content_type="application/json", body=json.dumps({"history": hist}))
        if path == "/api/chat/active":
            return r.fulfill(content_type="application/json", body=json.dumps({"alive": False}))
        return r.fulfill(content_type="application/json", body="{}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            # Freeze the 5s background history setInterval so ONLY the wake path can paint.
            page.add_init_script("""
                const _origSetInterval = window.setInterval;
                window.setInterval = function(fn, ms) {
                    if (ms === 5000) return 0;
                    return _origSetInterval.apply(this, arguments);
                };
            """)
            page.route("**/*", route)
            page.goto("http://body.test/chat")
            page.wait_for_function("document.body.innerText.includes('hi there')", timeout=10000)

            hist.extend([
                _item("s1", "assistant", "WAKE-CYCLED", "2026-12-21T20:42:00+00:00"),
                _item("s2", "assistant", "WAKE-GITHUB", "2026-12-21T21:07:00+00:00"),
                _item("s3", "assistant", "WAKE-GOODNIGHT", "2026-12-21T21:08:00+00:00"),
            ])

            page.evaluate("""
                Object.defineProperty(document, 'visibilityState', {value: 'visible', configurable: true});
                document.dispatchEvent(new Event('visibilitychange'));
            """)
            page.wait_for_function(
                "document.body.innerText.includes('WAKE-GOODNIGHT')",
                timeout=2000,
            )
            cards = page.locator("#thread .msg").all_inner_texts()
            joined = "\n".join(cards)
            assert joined.count("WAKE-CYCLED") == 1
            assert joined.count("WAKE-GITHUB") == 1
            assert joined.count("WAKE-GOODNIGHT") == 1
            idx_hi = next(i for i, c in enumerate(cards) if "hi there" in c)
            idx_s1 = next(i for i, c in enumerate(cards) if "WAKE-CYCLED" in c)
            idx_s2 = next(i for i, c in enumerate(cards) if "WAKE-GITHUB" in c)
            idx_s3 = next(i for i, c in enumerate(cards) if "WAKE-GOODNIGHT" in c)
            assert idx_hi < idx_s1 < idx_s2 < idx_s3
            assert not errors
        finally:
            browser.close()


def test_send_before_wake_poll_inserts_all_unseen_messages_above_send_bubble():
    html = _render_chat_html()
    hist = [
        _item("m1", "user", "earlier prompt", "2026-12-21T20:00:01+00:00", "t0"),
        _item("m2", "assistant", "earlier reply", "2026-12-21T20:00:02+00:00", "t0"),
    ]

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/history":
            return r.fulfill(content_type="application/json", body=json.dumps({"history": hist}))
        if path == "/api/chat/active":
            return r.fulfill(content_type="application/json", body=json.dumps({"alive": False}))
        if path == "/api/chat/send":
            body = json.loads(r.request.post_data or "{}")
            hist.append(_item("u-gap", "user", body.get("message", ""), "2026-12-21T21:37:00+00:00", "t-gap"))
            return r.fulfill(content_type="application/json", body=json.dumps({"turn_id": "t-gap"}))
        if path == "/api/chat/events":
            hist.append(_item("a-gap", "assistant", "REPLY-AFTER-GAP", "2026-12-21T21:37:05+00:00", "t-gap"))
            ev = {"type": "done", "text": "REPLY-AFTER-GAP", "display_text": "REPLY-AFTER-GAP", "display_body": "REPLY-AFTER-GAP"}
            return r.fulfill(
                status=200,
                headers={"Content-Type": "text/event-stream"},
                body="data: " + json.dumps(ev) + "\n\n",
            )
        return r.fulfill(content_type="application/json", body="{}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script("""
                const _origSetInterval = window.setInterval;
                window.setInterval = function(fn, ms) {
                    if (ms === 5000) return 0;
                    return _origSetInterval.apply(this, arguments);
                };
            """)
            page.route("**/*", route)
            page.goto("http://body.test/chat")
            page.wait_for_function("document.body.innerText.includes('earlier reply')", timeout=10000)

            # Five scheduler messages arrive on disk before the open tab polls.
            for idx in range(1, 6):
                extra = "\n\n[[options: Stale option A | Stale option B]]" if idx == 5 else ""
                hist.append(
                    _item(f"s{idx}", "assistant", f"GAP-MSG-{idx}{extra}", f"2026-12-21T21:0{idx}:00+00:00")
                )

            # User immediately sends a new message before any poll runs.
            page.fill("#input", "USER-AFTER-GAP")
            page.click("#send")
            page.wait_for_function(
                "document.body.innerText.includes('REPLY-AFTER-GAP') && document.body.innerText.includes('GAP-MSG-5')",
                timeout=5000,
            )

            cards = page.locator("#thread .msg").all_inner_texts()
            joined = "\n".join(cards)
            for idx in range(1, 6):
                assert joined.count(f"GAP-MSG-{idx}") == 1, f"GAP-MSG-{idx} missing or duplicated"
            assert joined.count("USER-AFTER-GAP") == 1
            assert joined.count("REPLY-AFTER-GAP") == 1

            gap_indices = [next(i for i, c in enumerate(cards) if f"GAP-MSG-{k}" in c) for k in range(1, 6)]
            user_idx = next(i for i, c in enumerate(cards) if "USER-AFTER-GAP" in c)
            reply_idx = next(i for i, c in enumerate(cards) if "REPLY-AFTER-GAP" in c)
            assert gap_indices == sorted(gap_indices)
            assert gap_indices[-1] < user_idx < reply_idx, (
                f"Expected pre-existing unseen messages above send bubble, got cards={cards}"
            )
            # Older pre-send messages inserted above an already-sent user turn must not leave stale pills active.
            assert page.locator("#thread .pills").count() == 0
            assert not errors
        finally:
            browser.close()


def test_utc_midnight_14_day_rolloff_does_not_freeze_history_sync():
    html = _render_chat_html()
    old_items = [
        _item(f"old-{i}", "assistant", f"OLD-DAY14-{i}", f"2026-12-07T10:00:0{i}+00:00")
        for i in range(8)
    ]
    keep_1 = _item("keep-1", "user", "KEEP-RECENT-1", "2026-12-21T23:55:00+00:00", "t-keep")
    keep_2 = _item("keep-2", "assistant", "KEEP-RECENT-2", "2026-12-21T23:55:05+00:00", "t-keep")
    hist = [*old_items, keep_1, keep_2]

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/history":
            return r.fulfill(content_type="application/json", body=json.dumps({"history": hist}))
        if path == "/api/chat/active":
            return r.fulfill(content_type="application/json", body=json.dumps({"alive": False}))
        return r.fulfill(content_type="application/json", body="{}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/*", route)
            page.goto("http://body.test/chat")
            page.wait_for_function("document.body.innerText.includes('KEEP-RECENT-2')", timeout=10000)
            assert page.locator("#thread .msg").count() == 10

            # 00:00 UTC roll-off: 8 old items drop out of the 14-day window while 2 new items arrive
            # (total length shrinks from 10 to 4).
            hist[:] = [
                keep_1,
                keep_2,
                _item("new-1", "assistant", "MORNING-AFTER-ROLLOFF-1", "2026-12-22T07:00:10+00:00"),
                _item("new-2", "assistant", "MORNING-AFTER-ROLLOFF-2", "2026-12-22T07:01:10+00:00"),
            ]
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_function(
                "document.body.innerText.includes('MORNING-AFTER-ROLLOFF-2')",
                timeout=2000,
            )
            text = page.locator("#thread").inner_text()
            assert text.count("MORNING-AFTER-ROLLOFF-1") == 1
            assert text.count("MORNING-AFTER-ROLLOFF-2") == 1
            assert text.count("KEEP-RECENT-1") == 1
            assert text.count("KEEP-RECENT-2") == 1
            assert not errors
        finally:
            browser.close()


def test_slash_command_does_not_swallow_next_scheduler_message():
    html = _render_chat_html()
    hist = [
        _item("m1", "user", "hello", "2026-12-21T20:00:01+00:00", "t0"),
        _item("m2", "assistant", "hi there", "2026-12-21T20:00:02+00:00", "t0"),
    ]

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/history":
            return r.fulfill(content_type="application/json", body=json.dumps({"history": hist}))
        if path == "/api/chat/active":
            return r.fulfill(content_type="application/json", body=json.dumps({"alive": False}))
        if path == "/api/commands":
            return r.fulfill(
                content_type="application/json",
                body=json.dumps({"commands": [{"name": "ping", "description": "check"}], "hash": "h1"}),
            )
        if path == "/api/commands/run":
            return r.fulfill(content_type="application/json", body=json.dumps({"text": "SLASH-PONG"}))
        return r.fulfill(content_type="application/json", body="{}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/*", route)
            page.goto("http://body.test/chat")
            page.wait_for_function("document.body.innerText.includes('hi there')", timeout=10000)
            # Wait for /api/commands to populate the picker before running /ping.
            page.fill("#input", "/")
            page.wait_for_function(
                "!!document.querySelector('.slash-item[data-cmd=\"/ping\"]')",
                timeout=3000,
            )

            page.fill("#input", "/ping")
            page.click("#send")
            page.wait_for_function("document.body.innerText.includes('SLASH-PONG')", timeout=3000)

            # /api/commands/run writes zero rows to /api/history; the next real push must not be swallowed.
            hist.append(_item("s-after-slash", "assistant", "PUSH-AFTER-SLASH", "2026-12-21T20:10:00+00:00"))
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_function("document.body.innerText.includes('PUSH-AFTER-SLASH')", timeout=2000)
            assert page.locator("#thread").inner_text().count("PUSH-AFTER-SLASH") == 1
            assert not errors
        finally:
            browser.close()
