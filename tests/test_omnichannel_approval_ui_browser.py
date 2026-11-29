"""Browser acceptance tests for omnichannel approval cards in tower/templates/chat.html:
1. AE_RENDER.approvals reconciles pending cards + settled verdicts immediately from /api/pulse.
2. Pending cards render delivered surfaces (.ac-surfaces).
3. Settled cards display which surface settled them (e.g. 'allowed via edge').
"""
from __future__ import annotations

from pathlib import Path

from jinja2 import Template
from playwright.sync_api import sync_playwright

import _assets

ROOT = Path(__file__).resolve().parent.parent


def _render_chat() -> str:
    return Template((ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")).render(
        body_version="1.28.151-mind", shell_version="0.28.3"
    )


def _make_router(html: str):
    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/approvals":
            return r.fulfill(content_type="application/json", body='{"pending":[],"closed":[]}')
        if path == "/api/history":
            return r.fulfill(content_type="application/json", body='{"messages":[]}')
        return r.fulfill(content_type="application/json", body="{}")

    return route


def test_browser_pulse_approvals_renders_surfaces_and_settles_with_winner():
    html = _render_chat()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.route("**/*", _make_router(html))
            page.goto("http://body.test/chat")
            page.wait_for_function("() => typeof window.AE_RENDER === 'object'")

            has_handler = page.evaluate("() => typeof (window.AE_RENDER && window.AE_RENDER.approvals) === 'function'")
            assert has_handler, "window.AE_RENDER.approvals must be registered for live pulse reconciliation"

            # 1. Push a pending approval via AE_RENDER.approvals with delivered surfaces
            state1 = page.evaluate(
                """() => {
                    window.AE_RENDER.approvals({
                        pending: [{
                            approval_id: 'omni_ui_1',
                            command: 'git push --force origin v1.28.151-mind',
                            tier: 'red',
                            timeout_minutes: 30,
                            delivered: { tower: 'sent', edge: 'seen', discord: 'sent' }
                        }],
                        closed: []
                    });
                    const card = document.querySelector('.approval-card');
                    const surf = card && card.querySelector('.ac-surfaces');
                    return {
                        cardPresent: !!card,
                        surfText: surf ? surf.textContent : '',
                        settled: card ? card.classList.contains('settled') : false,
                    };
                }"""
            )
            assert state1["cardPresent"], state1
            assert not state1["settled"], state1
            assert "tower" in state1["surfText"] and "edge" in state1["surfText"] and "discord" in state1["surfText"], state1

            # 2. Settle it via AE_RENDER.approvals (answered on edge)
            state2 = page.evaluate(
                """() => {
                    window.AE_RENDER.approvals({
                        pending: [],
                        closed: [{ id: 'omni_ui_1', outcome: 'approved', surface: 'edge' }]
                    });
                    const card = document.querySelector('.approval-card');
                    const verdict = card && card.querySelector('.ac-verdict');
                    return {
                        settled: card ? card.classList.contains('settled') : false,
                        allowed: card ? card.classList.contains('allowed') : false,
                        verdictText: verdict ? verdict.textContent : '',
                    };
                }"""
            )
            assert state2["settled"] and state2["allowed"], state2
            assert "via edge" in state2["verdictText"], state2
        finally:
            browser.close()
