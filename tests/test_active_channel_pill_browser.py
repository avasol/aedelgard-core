"""Browser verification: #sigLead shows which foreground channel holds the brain."""
from __future__ import annotations

import time

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page

INIT = (
    "window.streams=[];window.EventSource=class{constructor(u){this.url=u;this.readyState=1;"
    "streams.push(this);}close(){this.readyState=2;}};"
    "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
)

IDLE = {
    "brain_busy": False,
    "active_channels": [],
    "background": [],
    "drone_running": 0,
    "drone_waiting": 0,
    "pending_wake": False,
    "heartbeat": {"enabled": False},
    "next_action": {"state": "ready", "owner": "none", "counts": {}},
}
HEALTHY = {
    "drawers": 19250,
    "kg_active": 183,
    "queue_pending": 0,
    "queue_warn": False,
    "chroma_warn": False,
    "chroma_mb": 276.1,
}
SEALED = {
    "aedk_present": True,
    "continuous": True,
    "dirty": False,
    "last_push_at": time.time() - 30,
    "last_result": "ok",
}


def _api(activity):
    return {
        "/api/history": {"history": history()},
        "/api/model": MODEL,
        "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL,
        "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False},
        "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/activity": activity,
        "/api/readiness": {"ready": True, "summary": "memory, dreams, tools and disk ready"},
        "/api/palace-stats": HEALTHY,
        "/api/sync/shadow": SEALED,
    }


def _check_lead(activity, expected_text):
    def run(page):
        page.wait_for_selector("#sigLead[data-state='mind']")
        page.wait_for_function(
            "(exp) => { const el = document.querySelector('#sigLead .sig-text'); return el && el.textContent.trim() === exp; }",
            arg=expected_text,
        )
        lead = page.locator("#sigLead")
        assert lead.get_attribute("data-state") == "mind"
        assert lead.locator(".sig-text").inner_text().strip() == expected_text

    open_page(
        "chat.html",
        "/",
        run,
        ctx={"body_version": "t", "shell_version": ""},
        api=_api(activity),
        viewport=(1280, 900),
        init_script=INIT,
    )


def test_lead_pill_shows_discord_channel_when_busy():
    _check_lead({**IDLE, "brain_busy": True, "active_channels": ["Discord"]}, "Mind working \u00b7 Discord")


def test_lead_pill_shows_multiple_channels_when_busy():
    _check_lead(
        {**IDLE, "brain_busy": True, "active_channels": ["Discord", "Tower"]},
        "Mind working \u00b7 Discord, Tower",
    )


def test_lead_pill_stays_plain_mind_working_when_channels_empty():
    _check_lead({**IDLE, "brain_busy": True, "active_channels": []}, "Mind working")
