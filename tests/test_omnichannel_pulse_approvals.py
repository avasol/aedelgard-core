"""Acceptance tests for Gap 3 live push: /api/pulse includes approvals without countdown churn."""
from __future__ import annotations

import asyncio

from harness import ui_approval
from tower.app import create_tower


def test_pulse_includes_approvals_and_strips_remaining_seconds():
    app = create_tower(agent=None)
    client = app.test_client()

    loop = asyncio.new_event_loop()
    fut = loop.create_future()
    aid = "pulse_appr_01"
    ui_approval._pending[aid] = {
        "fut": fut,
        "loop": loop,
        "command": "rm -rf /tmp/pulse-test",
        "tier": "red",
        "ts": 0.0,
        "seen": False,
        "deadline": 9999999999.0,
        "timeout_minutes": 30,
        "surface": None,
        "delivered": {"tower": "sent", "edge": "registered"},
    }
    try:
        snap = client.get("/api/pulse").get_json()
        assert "approvals" in snap, f"approvals missing from /api/pulse keys={sorted(snap)}"
        ap = snap["approvals"]
        assert isinstance(ap.get("pending"), list)
        assert isinstance(ap.get("closed"), list)
        matching = [r for r in ap["pending"] if r.get("approval_id") == aid]
        assert len(matching) == 1
        # remaining_seconds must be stripped so the SSE pulse stays quiet while waiting
        assert "remaining_seconds" not in matching[0]
    finally:
        ui_approval._pending.pop(aid, None)
        loop.close()
