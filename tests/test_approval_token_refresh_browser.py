"""A Tower restart must not leave an open chat tab unable to approve.

The approval token is minted per boot and embedded in /chat when the page
loads. A tab left open across a restart reconnects and shows new cards, but
used to keep sending the dead token, so every Allow got "Rejected (403):
Approval requires an interactive Tower session." until the operator reloaded.

The card now re-reads the token from a fresh same-origin GET of /chat (exactly
what a reload does) and retries once. Nothing new is exposed: the token still
only comes from the chat page, and the server check is unchanged.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from jinja2 import Template

ROOT = Path(__file__).resolve().parents[1]
OLD, NEW = "token-from-the-previous-boot", "token-from-this-boot"


def test_allow_after_tower_restart_picks_up_the_new_token():
    pytest.importorskip("playwright.sync_api")
    from tests._tower_page import open_page

    fresh_chat = Template((ROOT / "tower/templates/chat.html").read_text(encoding="utf-8")).render(
        body_version="test", shell_version="", reveal_token="", approval_token=NEW)
    posts = []

    def approval(r):
        tok = r.request.headers.get("x-aedelgard-approval-token", "")
        posts.append(tok)
        if tok != NEW:
            return r.fulfill(status=403, content_type="application/json",
                             body='{"error":"Approval requires an interactive Tower session."}')
        return r.fulfill(content_type="application/json", body='{"status":"ok","allow":true}')

    def inspect(page):
        page.wait_for_selector(".ac-allow", timeout=8000)
        page.route("**/chat", lambda r: r.fulfill(content_type="text/html", body=fresh_chat))
        page.route("**/api/approval/*", approval)
        page.click(".ac-allow")
        page.wait_for_timeout(800)
        return page.inner_text(".approval-card, body")

    text, errors, _ = open_page(
        inspect,
        ctx={"body_version": "test", "shell_version": "", "reveal_token": "", "approval_token": OLD},
        api={
            "/api/approvals": {"pending": [{"approval_id": "restartcard", "command": "echo hi",
                                            "tier": "red", "reason": "test", "timeout_minutes": 30}],
                               "closed": []},
            "/api/chat/active": {"alive": False},
            "/api/history": {"history": []},
        },
    )

    assert not errors, errors
    assert posts and posts[-1] == NEW, f"approval never sent with the new boot's token: {posts}"
    assert len(posts) <= 2, f"must retry at most once: {posts}"
    assert "Rejected (403)" not in text, text
