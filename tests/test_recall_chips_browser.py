"""THE REMEMBERED CHIPS in a real browser (tower/static/remembered.js).

Real chat.html, real static assets, stubbed /api/* with invented data. The page
must show a reply's recalled memories as chips, open one in full, and let the
person set it aside or replace it, through the guarded routes and with the
per-boot token the chat page carries.
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from jinja2 import Template

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
HOSTILE = '<img src=x onerror="window.__pwned=1">Kettle'
LOCATED = {
    "kettle-1": {"id": "kettle-1", "wing": "agent", "room": "garden", "hall": "decisions", "status": "active",
                 "date": "2026-03-04", "preview": HOSTILE + " lives on the bench and was a gift from Mira",
                 "source": "2026-03-04.md", "superseded_by": "", "corridor": ""},
    "lamp-2": {"id": "lamp-2", "wing": "agent", "room": "garden", "hall": "projects", "status": "historical",
               "date": "2026-03-05", "preview": "The lamp room is on the second floor",
               "source": "2026-03-05.md", "superseded_by": "", "corridor": ""},
}


def _page(p, recalls, writes, *, retire=(200, {"ok": True}), update=(200, {"ok": True}), asked=None):
    html = Template((ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")).render(
        body_version="1.28.150-mind", shell_version="0.28.1", approval_token="tok-123")

    def route(r):
        u = urlparse(r.request.url)
        path, q = u.path, parse_qs(u.query)
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(content_type="text/html", body=html)
        body, status = {}, 200
        if asked is not None:
            asked.append(path)
        if path == "/api/recall/summary":
            body = {"turns": recalls}
        elif path == "/api/palace/locate":
            body = [LOCATED[i] for i in q["ids"][0].split(",") if i in LOCATED]
        elif path == "/api/recall/drawer":
            d = dict(LOCATED[q["id"][0]])
            d.pop("preview")
            d.update({"text": HOSTILE + " lives on the bench.\n\nIt was a gift from Mira.",
                      "truncated": False, "origin": "conversation", "confidence": 0.8})
            body = d
        elif path in ("/api/recall/retire", "/api/recall/update"):
            writes.append({"path": path, "body": json.loads(r.request.post_data or "{}"),
                           "token": r.request.headers.get("x-aedelgard-approval-token")})
            status, body = retire if path.endswith("retire") else update
        return r.fulfill(status=status, content_type="application/json", body=json.dumps(body))

    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", route)
    page.goto("http://body.test/chat")
    return browser, page, errors


def _attach(page, turn, fresh=False):
    page.evaluate(
        """([turn, fresh]) => { const d = document.createElement('div'); d.id = 'reply-' + turn;
            d.textContent = 'A reply.'; document.body.appendChild(d);
            window.AeRemembered.attach(d, turn, fresh); d.scrollIntoView(); }""", [turn, fresh])


# the summary's shape: distinct drawer ids per turn, in recall order
HITS = ["kettle-1", "lamp-2", "gone-9"]


def test_chips_show_what_the_reply_recalled_and_open_in_full():
    writes, asked = [], []
    with sync_playwright() as p:
        browser, page, errors = _page(p, {"t1": HITS}, writes, asked=asked)
        try:
            _attach(page, "t1")
            page.wait_for_selector("#reply-t1 .rem-chip")
            chips = page.eval_on_selector_all("#reply-t1 .rem-chip", "els => els.map(e => e.textContent)")
            # one chip per distinct drawer the palace still knows, in recall order
            assert len(chips) == 2
            assert chips[0].endswith("… · 4 Mar"), "a long preview is cut short, then dated"
            assert chips[0].startswith("<img src=x"), "a preview is shown as text, never parsed as markup"
            assert chips[1] == "The lamp room is on the second floor · 5 Mar"
            assert page.evaluate("window.__pwned") is None
            assert page.get_attribute("#reply-t1 .rem-chip[data-id='lamp-2']", "data-status") == "historical"
            assert page.text_content("#reply-t1 .rem-lbl") == "Remembered"

            page.click("#reply-t1 .rem-chip[data-id='kettle-1']")
            page.wait_for_selector("#reply-t1 .rem-text")
            assert page.text_content("#reply-t1 .rem-meta") == \
                "agent / garden · decisions · filed 4 Mar · confidence 80%"
            assert page.text_content("#reply-t1 .rem-text").endswith("It was a gift from Mira.")
            assert page.evaluate("window.__pwned") is None
            acts = page.eval_on_selector_all("#reply-t1 .rem-acts .rem-btn", "els => els.map(e => e.textContent)")
            assert acts == ["That’s wrong", "Update it", "Open in palace"]
            assert page.get_attribute("#reply-t1 .rem-link", "href") == "/palace#t=t1"

            # a reply that recalled nothing carries nothing
            _attach(page, "t0")
            page.wait_for_function("!document.querySelector('#reply-t0 .rem')")
            assert writes == [] and errors == []
            # ONE summary serves every reply loaded with the history, and the
            # chips never ask /api/recall: that stays behind "View details"
            # (tests/test_chat_recall_link_browser.py).
            assert asked.count("/api/recall/summary") == 1
            assert "/api/recall" not in asked
            # a reply that has just finished is not in that summary: ask again
            _attach(page, "t9", fresh=True)
            page.wait_for_function("!document.querySelector('#reply-t9 .rem')")
            assert asked.count("/api/recall/summary") == 2
        finally:
            browser.close()


def test_thats_wrong_needs_a_reason_then_sets_the_memory_aside():
    writes = []
    with sync_playwright() as p:
        browser, page, errors = _page(p, {"t1": HITS}, writes)
        try:
            _attach(page, "t1")
            page.click("#reply-t1 .rem-chip[data-id='kettle-1']")
            page.click("#reply-t1 .rem-acts .rem-btn:has-text('wrong')")
            page.click("#reply-t1 .rem-primary")                      # no reason yet
            assert page.text_content("#reply-t1 .rem-err") == "Say why, so the reason is kept with it."
            assert writes == []
            page.fill("#reply-t1 .rem-field", "the kettle was sold")
            page.click("#reply-t1 .rem-primary")
            page.wait_for_selector("#reply-t1 .rem-done")
            assert writes == [{"path": "/api/recall/retire", "token": "tok-123",
                               "body": {"id": "kettle-1", "reason": "the kettle was sold"}}]
            assert page.text_content("#reply-t1 .rem-done") == "Set aside. It is no longer recalled."
            assert page.get_attribute("#reply-t1 .rem-chip[data-id='kettle-1']", "data-status") == "historical"
            assert page.query_selector("#reply-t1 .rem-acts .rem-btn") is None
            assert errors == []
        finally:
            browser.close()


def test_update_sends_the_new_words_and_a_refusal_changes_nothing_on_screen():
    writes = []
    with sync_playwright() as p:
        browser, page, errors = _page(p, {"t1": HITS}, writes,
                                      update=(409, {"error": "The correction could not be filed."}))
        try:
            _attach(page, "t1")
            page.click("#reply-t1 .rem-chip[data-id='kettle-1']")
            page.click("#reply-t1 .rem-acts .rem-btn:has-text('Update')")
            assert page.input_value("#reply-t1 .rem-area").endswith("It was a gift from Mira.")
            page.fill("#reply-t1 .rem-area", "The kettle now lives in the pantry.")
            page.click("#reply-t1 .rem-primary")
            page.wait_for_selector("#reply-t1 .rem-err")
            assert writes[0]["path"] == "/api/recall/update" and writes[0]["token"] == "tok-123"
            assert writes[0]["body"] == {"id": "kettle-1", "content": "The kettle now lives in the pantry."}
            assert page.text_content("#reply-t1 .rem-err") == "The correction could not be filed."
            # refused: the chip is still live and the form is still there to retry
            assert page.get_attribute("#reply-t1 .rem-chip[data-id='kettle-1']", "data-status") is None
            assert page.query_selector("#reply-t1 .rem-primary") is not None
            assert errors == []
        finally:
            browser.close()


def test_chat_page_wires_the_chips_for_live_replies_and_history():
    src = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert '<script src="/static/remembered.js"></script>' in src
    assert '<link rel="stylesheet" href="/static/remembered.css">' in src
    assert src.count("window.AeRemembered.attach(") == 2
