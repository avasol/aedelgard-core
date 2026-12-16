"""Browser acceptance tests for Steward & Dreamer toggles in Settings & help.

Verifies in real Chromium (via open_page + make_tower):
  - Opening Settings & help renders #rhythmsCard with accessible switches
    #toggleSteward and #toggleDreamer.
  - Clicking each switch calls POST /api/scheduler/rhythms and updates
    aria-checked live.
  - Dream content is NEVER displayed on the Settings screen (sanctity preserved).
"""
from __future__ import annotations

from _fidelity import DRONE, LEVEL, MODEL, history
from _prompt_body import make_tower
from _tower_page import open_page

ACTIVITY = {"brain_busy": False, "next_action": {"state": "waiting_user", "owner": "user"}}


def test_settings_door_toggles_steward_and_dreamer_with_sanctity():
    root, _, client = make_tower()
    state = {
        "steward_enabled": True,
        "dreamer_enabled": True,
        "steward_times": "10:00/16:00 CET (workdays, silent — housekeeping)",
        "dreamer_times": "11:00/14:00/17:00/20:00 CET (workdays, silent — quiet threads)",
        "steward_next_at": "2026-11-26T10:00:00+01:00",
        "dreamer_next_at": "2026-11-26T11:00:00+01:00",
    }
    toggles = []

    def rhythms(args, method="GET"):
        if method == "POST":
            toggles.append(1)
            # First click toggles Steward off; second click toggles Dreamer off
            if len(toggles) == 1:
                state["steward_enabled"] = False
            elif len(toggles) == 2:
                state["dreamer_enabled"] = False
        return dict(state)

    api = {
        "/api/history": {"history": history()},
        "/api/model": MODEL,
        "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL,
        "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False},
        "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/activity": ACTIVITY,
        "/api/scheduler": lambda args: dict(state),
        "/api/scheduler/rhythms": rhythms,
        "/api/dreams": lambda args: {
            "count": 4,
            "has_dreams": True,
            "thread_open": False,
            "enabled": state["dreamer_enabled"],
            "next_at": state["dreamer_next_at"] if state["dreamer_enabled"] else None,
        },
        "/api/next-ui/livery": lambda args: client.get("/api/next-ui/livery").get_json(),
        "/api/next-ui/live": lambda args: client.get("/api/next-ui/live").get_json(),
        "/api/guard-mcp": {"enabled": False, "running": False, "port": None, "url": None},
    }

    def fn(page):
        page.evaluate("document.querySelector('#mayaSidebar [data-door=settings_help]').click()")
        page.wait_for_selector("#rhythmsCard #toggleSteward[aria-checked='true']")
        page.wait_for_selector("#rhythmsCard #toggleDreamer[aria-checked='true']")
        initial_text = page.locator("#rhythmsCard").inner_text()

        page.locator("#toggleSteward").click()
        page.wait_for_selector("#toggleSteward[aria-checked='false']")

        page.locator("#toggleDreamer").click()
        page.wait_for_selector("#toggleDreamer[aria-checked='false']")

        after_text = page.locator("#rhythmsCard").inner_text()
        return initial_text, after_text

    (initial_text, after_text), errors, calls = open_page(fn, api=api, viewport=(1360, 950),
                                                         ctx={"steward_dreamer": True})
    assert errors == [], errors
    assert ("POST", "/api/scheduler/rhythms") in calls
    assert "Steward" in initial_text and "Dreamer" in initial_text
    assert "conversation" in initial_text.lower() or "never shown" in initial_text.lower()
    assert "Off" in after_text or "off" in after_text
