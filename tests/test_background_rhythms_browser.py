"""Browser acceptance: background rhythms have their own place in the shell
(tower/static/signal-background.js).

In real Chromium (open_page), while only the Steward or the Dreamer is running:
  - the lead chip does not say "Mind working" and the brain pill does not glow;
  - a chip names the rhythm for as long as it runs, with its own Stop;
  - a toast says when it starts and when it finishes, and opens Memory on click;
  - Stop halts that rhythm's turn and nothing else;
  - nothing is announced for a rhythm that was already running when the page
    opened, beyond the chip.
"""
from __future__ import annotations

import json

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page

STEWARD = {"channel": "steward", "name": "Steward", "turn_id": "turn-steward"}
DREAMER = {"channel": "reflection", "name": "Dreamer", "turn_id": "turn-dreamer"}
SCRIPTS = {"signal_scripts": ["signal-bar.js", "signal-rhythms.js", "signal-background.js"],
           "steward_dreamer": True}


def _api(state):
    return {
        "/api/history": {"history": history()},
        "/api/model": MODEL,
        "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL,
        "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False},
        "/api/chat/halt": lambda args: {"status": "ok", "halted": True},
        "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/activity": lambda args: {"brain_busy": False, "drone_running": 0, "drone_waiting": 0,
                                       "background": state["background"],
                                       "next_action": {"state": "ready", "owner": "user"}},
        "/api/scheduler/rhythms": {"rhythms": []},
        "/api/guard-mcp": {"enabled": False, "running": False, "port": None, "url": None},
    }


def _open(fn, state, posts=None):
    def wrapped(page):
        def on_request(req):
            if req.method == "POST" and posts is not None and "/api/chat/halt" in req.url:
                posts.append(json.loads(req.post_data or "{}"))
        page.on("request", on_request)
        return fn(page)
    return open_page(wrapped, api=_api(state), viewport=(1360, 950), ctx=SCRIPTS)


def test_a_running_rhythm_shows_as_a_chip_and_the_conversation_stays_free():
    state = {"background": [STEWARD]}

    def fn(page):
        page.wait_for_selector("#aeBackground .bg-chip[data-channel='steward']")
        chip = page.locator("#aeBackground .bg-chip").inner_text()
        lead = page.locator("#sigLead").inner_text()
        glowing = page.evaluate("document.getElementById('brainPill').classList.contains('glowing')")
        toasts_on_open = page.locator("#aeBackground .bg-toast").count()
        state["background"] = []                                   # the Steward puts the turn down
        page.wait_for_selector("#aeBackground .bg-toast")
        toast = page.locator("#aeBackground .bg-toast").inner_text()
        chips_after = page.locator("#aeBackground .bg-chip").count()
        return chip, lead, glowing, toasts_on_open, toast, chips_after

    (chip, lead, glowing, toasts_on_open, toast, chips_after), errors, _ = _open(fn, state)
    assert errors == [], errors
    assert "Steward at work" in chip
    assert "Mind working" not in lead
    assert glowing is False
    assert toasts_on_open == 0, "a rhythm already running when the page opened is not announced as starting"
    assert "Steward finished" in toast
    assert chips_after == 0


def test_a_rhythm_that_starts_is_announced_and_can_be_stopped_on_its_own():
    state = {"background": []}
    posts = []

    def fn(page):
        page.wait_for_selector("#aeBackground", state="attached")     # empty while nothing runs
        idle_chips = page.locator("#aeBackground .bg-chip").count()
        state["background"] = [DREAMER]
        page.wait_for_selector("#aeBackground .bg-toast")
        toast = page.locator("#aeBackground .bg-toast").inner_text()
        page.wait_for_selector("#aeBackground .bg-chip[data-channel='reflection']")
        live = page.locator("#aeBackground").get_attribute("aria-live")
        page.locator("#aeBackground .bg-chip[data-channel='reflection'] .bg-stop").click()
        page.wait_for_function("document.querySelector('#aeBackground .bg-chip .bg-stop').disabled")
        stopping = page.locator("#aeBackground .bg-chip").inner_text()
        page.locator("#aeBackground .bg-toast").click()
        page.wait_for_selector("#mayaViewRhythms")
        pillar = page.evaluate("document.querySelector('#triadTabs [data-pillar].active').getAttribute('data-pillar')")
        return idle_chips, toast, live, stopping, pillar

    (idle_chips, toast, live, stopping, pillar), errors, _ = _open(fn, state, posts)
    assert errors == [], errors
    assert idle_chips == 0
    assert "Dreamer started" in toast
    assert live == "polite"
    assert posts == [{"turn_id": "turn-dreamer"}]
    assert "Stopping" in stopping
    assert pillar == "memory"
