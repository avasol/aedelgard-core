"""THE DOORS TELL THE TRUTH — the live workspace state and the chat doors show
what the body can read, and say so when it cannot. No stand-in values."""
from __future__ import annotations

import json
from types import SimpleNamespace

from _fidelity import DRONE, LEVEL, MODEL, history
from _prompt_body import make_body, make_tower
from _tower_page import open_page
from harness.workspace_live import build_live_workspace_state


# ── the live state ───────────────────────────────────────────────────────────

def test_brain_and_drone_are_read_never_assumed():
    root, _ = make_body()
    bare = build_live_workspace_state(root)["connections"]
    assert bare["brain"] == {"status": "unknown", "model": None}
    assert bare["drone"]["model"] is None and bare["drone"]["status"] == "none"
    (root / "drone_state.json").write_text(json.dumps({"selected": {"model": "drone-x"}}), encoding="utf-8")
    live = build_live_workspace_state(root, agent=SimpleNamespace(model="brain-x", tools=[{}, {}]))
    assert live["connections"]["brain"] == {"status": "connected", "model": "brain-x"}
    assert live["connections"]["drone"]["model"] == "drone-x"
    assert live["agreement"]["execution"]["summary"] == "Brain: brain-x · Worker drone: drone-x"
    assert "/workspace" not in [s["href"] for s in live["connections"]["surfaces"]]


def test_counts_come_from_the_body_or_are_called_unknown():
    root, _ = make_body()
    bare = build_live_workspace_state(root)
    cards = {c["id"]: c["title"] for c in bare["context_cards"]}
    assert cards["capabilities"] == "Capabilities (tool count unknown)"
    tools = next(c for c in bare["agreement"]["completion_checks"] if c["name"] == "tools")
    assert tools["detail"] == "check not available" and tools["ok"] is False
    live = build_live_workspace_state(root, agent=SimpleNamespace(model="m", tools=[{}, {}]))
    assert {c["id"]: c["title"] for c in live["context_cards"]}["capabilities"] == "Capabilities (2 tools)"
    checks = live["agreement"]["completion_checks"]
    assert live["agreement"]["outcome"] == f"{sum(c['ok'] for c in checks)} of {len(checks)} readiness checks pass"


def test_nothing_is_claimed_that_the_body_does_not_hold():
    root, _ = make_body()
    live = build_live_workspace_state(root)
    assert live["stepper"] == []                                   # no waymarks: no steps
    layers = [l for b in live["triad"]["prompt_studio"]["buckets"] for l in b["layers"]]
    assert layers and all("tokens" not in l for l in layers)       # sizes are measured, never listed
    assert live["settings_help"]["inspector"] == {"armed": False, "captured": False, "note": "Not armed"}
    assert "Dreams" not in [c["title"] for c in live["your_mind"]["cards"]]   # dreams are reported under Memory
    (root / "config" / "waymarks.json").write_text(json.dumps({"items": [{"text": "one", "done": True}]}), encoding="utf-8")
    assert [s["label"] for s in build_live_workspace_state(root)["stepper"]] == ["one"]


def test_the_spending_line_is_the_cap_the_harness_enforces():
    import re
    from pathlib import Path
    from harness import drone_service
    root, _ = make_body()
    limit = build_live_workspace_state(root)["agreement"]["spending_limit"]
    assert limit["default_usd"] == drone_service.DEFAULT_MAX_USD and limit["ceiling_usd"] == drone_service.MAX_USD_CEILING
    assert limit["summary"] == (f"A drone job stops at its cap: ${drone_service.DEFAULT_MAX_USD:.2f} by default, "
                                f"${drone_service.MAX_USD_CEILING:.2f} at most.")
    # the same two numbers, wherever else they are written: what the mind is told, and the room's own default
    told = (Path(drone_service.__file__).parent / "tools.py").read_text(encoding="utf-8")   # the drone_dispatch schema
    assert f"default {drone_service.DEFAULT_MAX_USD:.2f}, max {drone_service.MAX_USD_CEILING:.2f}" in told
    room = (Path(drone_service.__file__).parent / "drone_room.py").read_text(encoding="utf-8")
    assert re.search(r'job\.get\("max_usd", ([0-9.]+)\)', room).group(1) == f"{drone_service.DEFAULT_MAX_USD:.2f}"


# ── the doors, in the browser, fed by a real Tower on a synthetic body ───────

INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
ACTIVITY = {"brain_busy": False, "next_action": {"state": "waiting_user", "owner": "user"}}


def _open(fn, live=None, viewport=(1360, 950)):
    root, _, client = make_tower()
    posted = []

    def inheritance(args, method="GET"):
        # the stub cannot see request bodies, so it follows the page's own order of calls:
        # list, add, list, verify
        posted.append(1)
        if len(posted) == 2:
            client.post("/api/next-ui/inheritance", json={"action": "add", "title": "Carry this", "corridor": "general"})
        elif len(posted) == 4:
            items = client.post("/api/next-ui/inheritance", json={"action": "list"}).get_json()["items"]
            client.post("/api/next-ui/inheritance", json={"action": "verify", "id": items[0]["id"]})
        return client.post("/api/next-ui/inheritance", json={"action": "list"}).get_json()

    switched = []

    def guard(args, method="GET"):
        if method == "POST":
            switched.append(1)
        on = len(switched) % 2 == 1
        return {"enabled": on, "running": on, "port": 8790 if on else None,
                "url": "http://192.168.1.9:8790/mcp" if on else None}

    api = {
        "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}}, "/api/activity": ACTIVITY,
        "/api/next-ui/livery": lambda args, method="GET": (
            {"active_skin": "forest-moss", "tokens": {"--amber": "#a8d8a8"}} if method == "POST"
            else client.get("/api/next-ui/livery").get_json()),
        "/api/next-ui/live": live if live is not None else (lambda args: client.get("/api/next-ui/live").get_json()),
        "/api/next-ui/evidence": lambda args: client.get("/api/next-ui/evidence").get_json(),
        "/api/next-ui/inheritance": inheritance,
        "/api/guard-mcp": guard,
        "/api/guard-mcp/setup": {"url": "http://192.168.1.9:8790/mcp", "token": "tok-123",
                                 "command": "claude mcp add --transport http aedelgard-guard http://192.168.1.9:8790/mcp"},
    }

    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        return fn(page)
    return open_page("chat.html", "/", wrapped, ctx={"body_version": "t", "shell_version": "", "signal_scripts": ["signal-bar.js"]},
                     api=api, viewport=viewport, init_script=INIT)


def _door(page, pillar, door):
    page.evaluate(f"document.querySelector(\"#triadTabs [data-pillar='{pillar}']\").click();"
                  f"document.querySelector(\"#mayaSidebar [data-door='{door}']\").click()")


def test_brain_and_drone_door_shows_what_the_engine_block_shows():
    def fn(page):
        _door(page, "mind", "connections")
        page.wait_for_function("document.querySelectorAll('#mayaViewConnections .mwc-value').length === 3 && "
                               "![...document.querySelectorAll('#mayaViewConnections .mwc-value')].some(v => v.textContent === 'Reading…')")
        return page.evaluate("[...document.querySelectorAll('#mayaViewConnections .mwc-value')].map(v => v.textContent)")
    values, errors, _ = _open(fn)
    assert errors == [] and values == ["Claude X", "drone-flash", "Yours"]


def test_mission_door_draws_the_body_and_its_options_act():
    approval = {"decision": {"mode": "approval", "headline": "One decision.", "question": "Merge?",
                             "options": [{"id": "opt_0", "label": "Merge it", "badge": "Recommended", "summary": "s"},
                                         {"id": "opt_1", "label": "Wait", "summary": "s"}]}}

    def fn(page):
        _door(page, "mind", "mission")
        page.wait_for_selector("#mayaViewMission .mwc-option")
        text = page.locator("#mayaViewMission").inner_text()
        page.locator("#mayaViewMission .mwc-option[data-option='opt_1']").click()
        page.wait_for_function("document.activeElement && document.activeElement.id === 'input'")
        return text, page.evaluate("document.getElementById('input').value"), page.locator("#mayaWorkspaceCanvas").is_visible()
    (text, composer, canvas_open), errors, calls = _open(fn, live=approval)
    assert errors == []
    assert "Merge?" in text and "Merge it" in text and "next-ui" not in text      # only what the body sent
    assert composer == "Wait" and canvas_open is False                             # the choice waits in the composer
    assert ("POST", "/api/chat") not in calls                                      # sending stays the person's act


def test_evidence_door_is_empty_when_the_body_is_and_inheritance_works():
    def fn(page):
        _door(page, "knowledge", "evidence")
        page.wait_for_selector("#inheritanceList")
        page.wait_for_function("document.getElementById('inheritanceList').textContent.indexOf('Nothing handed down') === 0")
        empty = page.locator("#mayaViewEvidence").inner_text()
        page.fill("#inheritanceTitle", "Carry this")
        page.locator("#mayaViewEvidence form button").click()
        page.wait_for_function("document.getElementById('inheritanceList').textContent.indexOf('proposed') !== -1")
        page.locator("#inheritanceList button", has_text="Verify").click()
        page.wait_for_function("document.getElementById('inheritanceList').textContent.indexOf('verified') !== -1")
        return empty, page.locator("#inheritanceList").inner_text()
    (empty, after), errors, _ = _open(fn)
    assert errors == []
    assert "No evidence records on this body" in empty and "Migration plan" not in empty
    assert "Carry this" in after and "Verify" not in after


def test_settings_door_offers_the_bodys_liveries_and_wears_the_choice():
    def fn(page):
        page.evaluate("document.querySelector('#mayaSidebar [data-door=settings_help]').click()")
        page.wait_for_selector("#liveryRow [data-livery-pick]")
        picks = page.evaluate("[...document.querySelectorAll('#liveryRow [data-livery-pick]')].map(b => b.dataset.liveryPick)")
        page.locator("#liveryRow [data-livery-pick='forest-moss']").click()
        page.wait_for_function("document.querySelector(\"#liveryRow [data-livery-pick='forest-moss']\").getAttribute('aria-pressed') === 'true'")
        return picks, page.evaluate("document.documentElement.getAttribute('data-livery')")
    (picks, worn), errors, calls = _open(fn)
    assert errors == []
    assert picks == ["obsidian-gold", "starlight-silver", "forest-moss"] and worn == "forest-moss"
    assert ("POST", "/api/next-ui/livery") in calls



def test_settings_door_switches_the_lan_guard_and_offers_the_skill():
    def fn(page):
        page.evaluate("document.querySelector('#mayaSidebar [data-door=settings_help]').click()")
        page.wait_for_selector("#guardMcpSwitch[aria-checked='false']")
        off = page.locator("#guardMcp").inner_text()
        page.locator("#guardMcpSwitch").click()
        page.wait_for_selector("#guardMcp a[download]")
        on = page.locator("#guardMcp").inner_text()
        href = page.locator("#guardMcp a[download]").get_attribute("href")
        page.locator("#guardMcpSwitch").click()
        page.wait_for_selector("#guardMcpSwitch[aria-checked='false']")
        return off, on, href, page.locator("#guardMcp a[download]").count()
    (off, on, href, links_after), errors, calls = _open(fn)
    assert errors == []
    assert "the port is closed" in off and "192.168" not in off
    assert "Listening at http://192.168.1.9:8790/mcp" in on and "not encrypted" in on
    assert "tok-123" not in on                                          # the token is copied, never drawn
    assert href == "/api/guard-mcp/skill" and links_after == 0
    assert calls.count(("POST", "/api/guard-mcp")) == 2
