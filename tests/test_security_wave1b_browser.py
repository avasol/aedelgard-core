"""Wave 1B security hardening browser test (Playwright Chromium).

Verifies that `chat.html` embeds `<meta name="ae-approval-token">` and sends
`X-Aedelgard-Approval-Token` when clicking Allow/Deny on an approval card.
"""
from __future__ import annotations

import pytest


def test_chat_html_sends_approval_token_header_in_browser():
    pytest.importorskip("playwright.sync_api")
    from tests._tower_page import open_page

    captured = {}
    sentinel_tok = "wave1b-browser-approval-token-xyz"

    def inspect(page):
        page.wait_for_selector(".ac-deny", timeout=8000)
        page.route(
            "**/api/approval/*",
            lambda r: captured.update({
                "url": r.request.url,
                "headers": {k.lower(): v for k, v in r.request.headers.items()},
            }) or r.fulfill(content_type="application/json", body='{"status":"ok","allow":false}'),
        )
        page.click(".ac-deny")
        page.wait_for_timeout(400)
        return captured

    _, errors, _ = open_page(
        inspect,
        ctx={
            "body_version": "test",
            "shell_version": "",
            "reveal_token": "",
            "approval_token": sentinel_tok,
        },
        api={
            "/api/approvals": {
                "pending": [{
                    "approval_id": "wave1bcard",
                    "command": "echo check",
                    "tier": "red",
                    "reason": "verification",
                    "timeout_minutes": 30,
                }],
                "closed": [],
            },
            "/api/chat/active": {"alive": False},
            "/api/history": {"history": []},
        },
    )

    assert not errors, f"Unexpected page errors: {errors}"
    assert "/api/approval/wave1bcard" in captured.get("url", ""), f"POST not captured: {captured}"
    assert captured.get("headers", {}).get("x-aedelgard-approval-token") == sentinel_tok, (
        f"Expected X-Aedelgard-Approval-Token={sentinel_tok!r}, got headers={captured.get('headers')}"
    )
