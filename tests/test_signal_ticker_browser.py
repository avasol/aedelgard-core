"""PROTECTED — job signal-ticker-1 (docs/SPEC_signal_convoy.md §4).

The ticker: when something happens (a drone starts, a decision is needed) the
bar says so for a moment, beside the lead chip. It hears the page's own
'ae:pulse' announcements and asks the body nothing itself."""
from __future__ import annotations

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page

SCRIPT = "signal-ticker.js"
SCRIPTS = ["signal-bar.js", SCRIPT]

INIT = ("window.streams=[];window.EventSource=class{constructor(u){this.url=u;this.readyState=1;"
        "streams.push(this);}close(){this.readyState=2;}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
        "window.AE_TICKER_MS=500;")
API = {
    "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
    "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
    "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
    "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
    "/api/cascade/summary": {"counts": {}},
    "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
}
OLD = {"kind": "drone.lifecycle", "title": "Drone aaaa1111 PASS ($0.08)", "detail": "old news", "ts": "2026-04-01T09:00:00+00:00"}
STARTED = {"kind": "drone.lifecycle", "title": "Drone bbbb2222 STARTED", "detail": "Fix calc.py so that check_calc.py passes.",
           "ts": "2026-04-01T10:00:00+00:00"}
DECISION = {"kind": "decision.required", "title": "Decision required", "detail": "<b>Merge</b> | Wait",
            "ts": "2026-04-01T10:05:00+00:00"}

SAY = "(ev) => window.dispatchEvent(new CustomEvent('ae:pulse', {detail: {event: ev}}))"
READ = """(() => { const t = document.getElementById('sigTicker'); if (!t) return null;
    const r = t.getBoundingClientRect(), l = document.getElementById('sigLead').getBoundingClientRect();
    return {shown: !t.hidden && r.width > 0, text: t.textContent.trim(), title: t.title, kind: t.dataset.kind || '',
            attn: t.classList.contains('attn'), html: t.innerHTML, afterLead: r.left >= l.right - 1,
            sameRow: Math.abs((r.top + r.height / 2) - (l.top + l.height / 2)) <= 4}; })()"""


def _open(fn, calls_out=None):
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / "tower/static" / SCRIPT
    assert script.is_file(), f"tower/static/{SCRIPT} does not exist yet"

    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        page.wait_for_function("!!document.getElementById('sigTicker')")
        return fn(page)
    return open_page("chat.html", "/", wrapped, ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS},
                     api=API, viewport=(1280, 900), init_script=INIT)


def test_quiet_until_something_new_happens():
    def fn(page):
        start = page.evaluate(READ)
        page.evaluate(SAY, OLD)                       # the first event heard is the past, not news
        page.wait_for_timeout(150)
        first = page.evaluate(READ)
        page.evaluate(SAY, OLD)                       # the same event again is still not news
        page.wait_for_timeout(150)
        return start, first, page.evaluate(READ)
    (start, first, again), errors, calls = _open(fn)
    assert errors == []
    assert start["shown"] is False and first["shown"] is False and again["shown"] is False
    assert ("GET", "/api/mission/canopy") not in calls and ("GET", "/api/mission/events") not in calls


def test_a_new_event_is_shown_beside_the_lead_chip_then_steps_back():
    def fn(page):
        page.evaluate(SAY, OLD)
        page.evaluate(SAY, STARTED)
        page.wait_for_function("!document.getElementById('sigTicker').hidden")
        shown = page.evaluate(READ)
        page.wait_for_function("document.getElementById('sigTicker').hidden", timeout=4000)
        return shown, page.evaluate(READ)
    (shown, gone), errors, _ = _open(fn)
    assert errors == []
    assert shown["shown"] and shown["text"] == "Drone bbbb2222 STARTED" and shown["kind"] == "drone.lifecycle"
    assert shown["title"] == STARTED["detail"] and shown["attn"] is False
    assert shown["afterLead"] and shown["sameRow"]
    assert gone["shown"] is False                     # it steps back after AE_TICKER_MS


def test_a_decision_stays_until_the_next_event_and_text_is_never_markup():
    def fn(page):
        page.evaluate(SAY, OLD)
        page.evaluate(SAY, DECISION)
        page.wait_for_function("!document.getElementById('sigTicker').hidden")
        page.wait_for_timeout(1200)                   # well past AE_TICKER_MS
        held = page.evaluate(READ)
        page.evaluate(SAY, STARTED)
        page.wait_for_function("document.getElementById('sigTicker').textContent.indexOf('STARTED') !== -1")
        return held, page.evaluate(READ)
    (held, nxt), errors, _ = _open(fn)
    assert errors == []
    assert held["shown"] and held["attn"] and held["text"] == "Decision required"
    assert held["title"] == "<b>Merge</b> | Wait" and "<b>" not in held["html"]
    assert nxt["attn"] is False and nxt["kind"] == "drone.lifecycle"


def test_a_click_opens_the_mission_and_a_pulse_without_an_event_changes_nothing():
    def fn(page):
        page.evaluate(SAY, OLD)
        page.evaluate(SAY, DECISION)
        page.wait_for_function("!document.getElementById('sigTicker').hidden")
        page.evaluate("window.dispatchEvent(new CustomEvent('ae:pulse', {detail: {activity: {}}}))")
        page.evaluate("window.dispatchEvent(new CustomEvent('ae:pulse', {detail: {event: null}}))")
        page.wait_for_timeout(150)
        still = page.evaluate(READ)
        page.evaluate("window.__door = null; document.querySelector('#mayaSidebar [data-door=\"mission\"]')"
                      ".addEventListener('click', () => { window.__door = 'mission'; })")
        page.locator("#sigTicker").click()
        return still, page.evaluate("window.__door")
    (still, door), errors, _ = _open(fn)
    assert errors == []
    assert still["shown"] and still["text"] == "Decision required"
    assert door == "mission"
