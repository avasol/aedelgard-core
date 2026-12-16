"""Browser acceptance: Steward & Dreamer is the first screen under Memory.

In real Chromium (open_page + make_tower), with signal-rhythms.js loaded:
  - choosing the Memory pillar opens #mayaViewRhythms, not the Palace;
  - both rhythms are drawn with their explanation, model picker, spend and
    brief, and the workday strip;
  - a switch and a model choice each POST /api/scheduler/rhythms and the screen
    re-reads itself;
  - no dream content is on the page.
Without the script, Memory still opens on the Palace.
"""
from __future__ import annotations

import json

from _fidelity import DRONE, LEVEL, MODEL, history
from _prompt_body import make_tower
from _tower_page import open_page

ACTIVITY = {"brain_busy": False, "next_action": {"state": "waiting_user", "owner": "user"}}


def _rhythm(key, name, channel, times, next_at):
    return {
        "key": key, "name": name, "channel": channel, "enabled": True, "times": times, "next_at": next_at,
        "model": None, "effective_model": "claude-fable-5-2",
        "explain": {"what": f"{name} WHAT text.", "gives": f"{name} GIVES text.", "costs": f"{name} COSTS text."},
        "prompt": f"[SYSTEM:{channel.upper()}] the brief for {name}",
        "spend": {"calls": 12, "usd": 3.4, "usd_this_month": 1.2, "models": ["claude-fable-5-2"], "last": "2026-11-25"},
    }


def _panel():
    return {
        "rhythms": [
            _rhythm("steward", "Steward", "steward", "10:00/16:00 CET (workdays, silent — housekeeping)",
                    "2026-11-26T10:00:00+01:00"),
            _rhythm("dreamer", "Dreamer", "reflection", "11:00/14:00/17:00/20:00 CET (workdays, silent — quiet threads)",
                    "2026-11-26T11:00:00+01:00"),
        ],
        "brain": {"model": "claude-fable-5-2", "provider": "anthropic"},
        "models": [
            {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5", "provider": "anthropic", "tier": "fast",
             "input_per_1m": 1.0, "output_per_1m": 5.0},
            {"id": "claude-fable-5-2", "label": "Claude Fable 5.2", "provider": "anthropic", "tier": "flagship",
             "input_per_1m": 10.0, "output_per_1m": 50.0},
        ],
        "catalogue_updated_at": "2026-11-25T06:00:48Z",
        "other_providers_note": "A rhythm can run on any chat model from your brain's provider (anthropic).",
    }


def _api(client, panel, posts):
    def rhythms(args, method="GET"):
        return panel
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
        "/api/activity": ACTIVITY,
        "/api/scheduler/rhythms": rhythms,
        "/api/dreams": {"count": 4, "has_dreams": True, "thread_open": True, "enabled": True, "next_at": None},
        "/api/next-ui/livery": lambda args: client.get("/api/next-ui/livery").get_json(),
        "/api/next-ui/live": lambda args: client.get("/api/next-ui/live").get_json(),
        "/api/guard-mcp": {"enabled": False, "running": False, "port": None, "url": None},
    }


def test_memory_opens_on_steward_and_dreamer_and_both_can_be_set():
    _, _, client = make_tower()
    panel, posts = _panel(), []

    def fn(page):
        def on_request(req):
            if req.method == "POST" and req.url.endswith("/api/scheduler/rhythms"):
                body = json.loads(req.post_data or "{}")
                posts.append(body)
                for r in panel["rhythms"]:          # the stubbed body applies the write
                    if r["key"] + "_enabled" in body:
                        r["enabled"] = body[r["key"] + "_enabled"]
                    if r["key"] + "_model" in body:
                        r["model"] = body[r["key"] + "_model"]
                        r["effective_model"] = r["model"] or "claude-fable-5-2"
        page.on("request", on_request)

        page.locator("#triadTabs [data-pillar='memory']").click()
        page.wait_for_selector("#mayaViewRhythms #rh-steward")
        page.wait_for_selector("#mayaViewRhythms #rh-dreamer")
        first = page.locator("#mayaViewRhythms").inner_text()
        active = page.evaluate("document.querySelector('#mayaSidebar [data-door].active').getAttribute('data-door')")
        marks = page.locator("#mayaViewRhythms svg.rh-day rect, #mayaViewRhythms svg.rh-day circle").count()
        palace_frames = page.locator("#mayaViewPalace").count()

        page.locator("#rhToggle-steward").click()
        page.wait_for_selector("#rhToggle-steward[aria-checked='false']")
        page.locator("#rhModel-dreamer").select_option("claude-haiku-5-5")
        page.wait_for_function("document.querySelector('#rh-dreamer .rh-runs').textContent.includes('claude-haiku-5-5')")
        after = page.locator("#mayaViewRhythms").inner_text()
        return first, after, active, marks, palace_frames

    out, errors, calls = open_page(fn, api=_api(client, panel, posts), viewport=(1360, 950),
                                   ctx={"signal_scripts": ["signal-bar.js", "signal-rhythms.js"],
                                        "steward_dreamer": True})
    first, after, active, marks, palace_frames = out
    assert errors == [], errors
    assert active == "rhythms" and palace_frames == 0
    assert marks == 6, "two Steward ticks and four Dreamer ticks on the workday strip"
    for name in ("Steward", "Dreamer"):
        for part in ("WHAT", "GIVES", "COSTS"):
            assert f"{name} {part} text." in first
    assert "$3.40" in first and "$1.20" in first
    assert posts == [{"steward_enabled": False}, {"dreamer_model": "claude-haiku-5-5"}]
    assert "Paused" in after
    assert "never shown" in first.lower()


def test_without_the_script_memory_still_opens_on_the_palace():
    _, _, client = make_tower()

    def fn(page):
        page.locator("#triadTabs [data-pillar='memory']").click()
        page.wait_for_selector("#mayaViewPalace")
        return page.locator("#mayaViewRhythms").count()

    count, errors, _ = open_page(fn, api=_api(client, _panel(), []), viewport=(1360, 950))
    assert errors == [], errors
    assert count == 0
