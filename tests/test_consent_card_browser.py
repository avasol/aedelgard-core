"""Real-chromium acceptance — the consent card, rendered by the ACTUAL Tower.

The string-level checks in test_consent_card_render.py prove the branch exists.
They do not prove it RENDERS (S006: a green assertion through an instrument that
never ran the real path is zero). This file drives chat.html in chromium through
the real recovery path — the page's own `recoverApprovalCards()`, which polls
`/api/approvals` every 5 s — with a REAL waiting consent gate in the payload.

It asserts what the human sees: the title, the size in MB, the "cannot see"
reason, an Allow and a Deny, and that a click POSTs an allow to the real route.
"""
import _fidelity

import pytest

from harness import drone_kit as dk

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PINS = json.loads((ROOT / "harness" / "runtime_pins.json").read_text(encoding="utf-8"))
CARD = dk.card(PINS, "linux-aarch64")

ROW = {"approval_id": "c0ffee1234", "kind": "consent",
       "title": CARD["title"], "body": CARD["body"],
       "size_bytes": CARD["size_bytes"], "command": CARD["command"],
       "tier": "consent", "remaining_seconds": 600, "timeout_minutes": 10}


def test_consent_card_renders_in_the_real_tower():
    def check(page):
        page.wait_for_selector(".approval-card.consent", timeout=8000)
        return page.evaluate("""() => {
            const c = document.querySelector('.approval-card.consent');
            return {cls: c.className,
                    head: c.querySelector('.ac-head').textContent.trim(),
                    title: c.textContent,
                    size: c.querySelector('.ac-size').textContent.trim(),
                    body: c.querySelector('.ac-body-text').textContent,
                    allow: !!c.querySelector('.ac-allow'),
                    deny: !!c.querySelector('.ac-deny'),
                    buttons: c.querySelectorAll('button').length};
        }""")
    got, errors = _fidelity.run(check, approvals=[ROW])
    assert not errors, errors
    assert "consent" in got["cls"] and "defcon" not in got["cls"]
    assert "the drone kit" in got["head"].lower()
    assert CARD["title"] in got["title"]
    assert "352" in got["size"]
    assert "Without Playwright the drone cannot see" in got["body"]
    assert got["allow"] and got["deny"] and got["buttons"] == 2


def test_a_click_posts_the_allow_to_the_real_route():
    posted = {}

    def check(page):
        page.wait_for_selector(".approval-card.consent .ac-allow", timeout=8000)
        page.route("**/api/approval/*", lambda r: posted.update(
            {"url": r.request.url, "body": r.request.post_data}) or
            r.fulfill(content_type="application/json", body='{"status":"ok"}'))
        page.click(".approval-card.consent .ac-allow")
        page.wait_for_timeout(400)
        return page.evaluate("""() => {
            const c = document.querySelector('.approval-card');
            return {settled: c.classList.contains('settled'),
                    allowed: c.classList.contains('allowed'),
                    disabled: [...c.querySelectorAll('button')].every(b => b.disabled)};
        }""")
    got, errors = _fidelity.run(check, approvals=[ROW])
    assert not errors, errors
    assert "/api/approval/c0ffee1234" in posted.get("url", "")
    assert '"allow":true' in (posted.get("body") or "").replace(" ", "")
    assert got["settled"] and got["allowed"] and got["disabled"]


def test_the_ordinary_command_card_still_renders_red():
    """No regression: a red-tier gate keeps its own card and its own words."""
    row = {"approval_id": "deadbeef01", "command": "git push --force",
           "tier": "red", "remaining_seconds": 600, "timeout_minutes": 10}

    def check(page):
        page.wait_for_selector(".approval-card", timeout=8000)
        return page.evaluate("""() => {
            const c = document.querySelector('.approval-card');
            return {cls: c.className, text: c.textContent,
                    hasAllow: !!c.querySelector('.ac-allow')};
        }""")
    got, errors = _fidelity.run(check, approvals=[row])
    assert not errors, errors
    assert "consent" not in got["cls"]
    assert "destructive" in got["text"] or "permission required" in got["text"]
    assert "git push --force" in got["text"]
    assert got["hasAllow"]
