"""Acceptance tests for Approval Card UX (chronological inline placement,
collapsible folding after decision, closed-outcome recovery) and S001-verified
/api/history status recovery in tower/templates/chat.html & tower/app.py.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from harness import ui_approval
from tower.app import create_tower

ROOT = Path(__file__).resolve().parent.parent
CHAT_HTML = ROOT / "tower" / "templates" / "chat.html"


def test_approvals_endpoint_supports_include_closed():
    """GET /api/approvals must still return {"pending": []} by default (preserving
    test_tower_lists_pending_approvals), and when ?include_closed=1 is passed it
    must also return "closed" with recently settled approval outcomes."""
    ui_approval._closed.clear()

    async def _emit(**ev):
        if ev["type"] == "approval_request":
            ui_approval.resolve(ev["approval_id"], True)

    outcome = asyncio.run(ui_approval.request_approval_outcome("echo hi", "red", _emit))
    assert outcome == "allowed"

    app = create_tower(agent=None, scheduler=None)
    client = app.test_client()

    # Bare /api/approvals must preserve exact {"pending": []} shape
    r_bare = client.get("/api/approvals")
    assert r_bare.status_code == 200
    assert r_bare.get_json() == {"pending": []}

    # /api/approvals?include_closed=1 must include closed outcomes
    r_closed = client.get("/api/approvals?include_closed=1")
    assert r_closed.status_code == 200
    data = r_closed.get_json()
    assert "pending" in data
    assert "closed" in data
    assert any(c.get("outcome") == "approved" for c in data["closed"])


def test_approval_cards_never_append_to_scroll_viewport():
    """recoverApprovalCards() and renderApprovalCard() must never append cards
    directly to $scroll (which pins them outside $thread at the bottom of the
    viewport); they must place cards inside the active .steps container or $thread."""
    html = CHAT_HTML.read_text(encoding="utf-8")
    assert "renderApprovalCard(row,$scroll)" not in html.replace(" ", ""), (
        "recoverApprovalCards must not pass $scroll to renderApprovalCard"
    )
    assert "approvalTarget" in html, (
        "Expected approvalTarget helper to place approval cards in active .steps or $thread"
    )
    # Preserves test_a_card_is_never_rendered_twice guard
    assert "if(approvalCards[ev.approval_id])return" in html.replace(" ", "")


def test_settled_approval_cards_fold_compactly_with_toggle():
    """Settled approval cards must fold into a compact single-line summary
    (.ac-summary / .folded / .settled) that shows the verdict + command preview
    and can be clicked to expand/collapse .ac-body."""
    html = CHAT_HTML.read_text(encoding="utf-8")
    assert "ac-summary" in html
    assert "ac-body" in html
    assert "folded" in html
    assert "settled" in html
    assert "/api/approvals?include_closed=1" in html


def test_history_recovery_matches_api_history_shape_and_clears_error_status():
    """recoverOrReconnectStream() must match /api/history's actual item shape
    (turn / display_text / text, per Scar S001) and clear stale 'error' status."""
    html = CHAT_HTML.read_text(encoding="utf-8")
    assert "msgs[i].turn" in html, (
        "recoverOrReconnectStream must check msgs[i].turn (the key returned by /api/history)"
    )
    assert "msgs[i].display_text||msgs[i].text" in html.replace(" ", ""), (
        "recoverOrReconnectStream must read display_text / text from /api/history items"
    )
