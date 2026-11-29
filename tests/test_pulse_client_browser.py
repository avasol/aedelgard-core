"""PROTECTED — job pulse-client-1 (docs/SPEC_signal_convoy.md §3).

The chat page listens to one event stream instead of polling six endpoints.
While the stream speaks the timers are silent; if it breaks, polling resumes."""
from __future__ import annotations

import time

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page

SCRIPT = "signal-pulse.js"
SCRIPTS = ["signal-bar.js", SCRIPT]

# an EventSource the test can speak through, and a record of every pulse the page announces
INIT = ("window.streams=[];window.pulses=[];"
        "window.EventSource=class{constructor(u){this.url=u;this.readyState=1;streams.push(this);}"
        "close(){this.readyState=2;}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
        "window.addEventListener('ae:pulse',e=>pulses.push(e.detail));")

IDLE = {"brain_busy": False, "drone_running": 0, "drone_waiting": 0, "pending_wake": False,
        "heartbeat": {"enabled": False}, "next_action": {"state": "ready", "owner": "none", "counts": {}}}
WAITING = dict(IDLE, next_action={"state": "waiting_user", "owner": "user", "counts": {"waiting_user": 1}})
HEALTHY = {"drawers": 19250, "kg_active": 183, "queue_pending": 0, "queue_warn": False,
           "chroma_warn": False, "chroma_mb": 276.1}
QUEUED = dict(HEALTHY, queue_pending=2684, queue_warn=True)
SEALED = {"aedk_present": True, "continuous": True, "dirty": False,
          "last_push_at": time.time() - 30, "last_result": "ok"}
STALE = dict(SEALED, dirty=True, last_push_at=time.time() - 2400)
READY = {"ready": True, "summary": "memory, dreams, tools and disk ready"}
TIDE = {"at_work": 0, "stalled": 0, "groups": []}
POLLED = ["/api/activity", "/api/readiness", "/api/drone/tide", "/api/drone", "/api/sync/shadow",
          "/api/palace-stats"]

API = {
    "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
    "/api/drone/tide": TIDE, "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
    "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
    "/api/cascade/summary": {"counts": {}}, "/api/activity": IDLE, "/api/readiness": READY,
    "/api/palace-stats": HEALTHY, "/api/sync/shadow": SEALED,
    "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
}

SPEAK = """(snap) => { const s = streams.find(x => x.url.indexOf('/api/pulse/events') !== -1);
                       s.onmessage({data: JSON.stringify(snap)}); }"""
COUNT = """(paths) => Object.fromEntries(paths.map(p => [p, performance.getEntriesByType('resource')
            .filter(e => new URL(e.name).pathname === p).length]))"""


def _open(fn):
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / "tower/static" / SCRIPT
    assert script.is_file(), f"tower/static/{SCRIPT} does not exist yet"

    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        page.wait_for_function("streams.some(x => x.url.indexOf('/api/pulse/events') !== -1)")
        return fn(page)
    return open_page("chat.html", "/", wrapped, ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS},
                     api=API, viewport=(1280, 900), init_script=INIT)


def test_the_page_opens_exactly_one_pulse_stream():
    n, errors, _ = _open(lambda p: p.evaluate("streams.filter(x => x.url.indexOf('/api/pulse/events') !== -1).length"))
    assert errors == [] and n == 1


def test_a_snapshot_paints_every_signal_and_is_announced():
    def fn(page):
        page.evaluate(SPEAK, {"activity": WAITING, "readiness": READY, "tide": TIDE, "drone": DRONE,
                              "shadow": STALE, "palace": QUEUED, "event": None})
        page.wait_for_selector("#sigLead[data-state='you']")
        page.wait_for_selector("#sigMemory[data-state='warn']")
        page.wait_for_selector("#sigVault[data-state='warn']")
        return (page.locator("#sigMemory .sig-text").inner_text(), page.locator("#sigVault .sig-text").inner_text(),
                page.evaluate("pulses.length"), page.evaluate("pulses[pulses.length - 1].palace.queue_pending"))
    (mem, vault, announced, queued), errors, _ = _open(fn)
    assert errors == []
    assert mem == "2,684 queued" and vault == "Unsealed"
    assert announced >= 1 and queued == 2684                     # window hears 'ae:pulse' with the merged state


def test_a_change_alone_updates_its_signal_and_leaves_the_rest():
    def fn(page):
        page.evaluate(SPEAK, {"activity": WAITING, "readiness": READY, "tide": TIDE, "drone": DRONE,
                              "shadow": SEALED, "palace": QUEUED, "event": None})
        page.wait_for_selector("#sigLead[data-state='you']")
        page.evaluate(SPEAK, {"activity": IDLE})                 # a delta: only what changed
        page.wait_for_selector("#sigLead[data-state='idle']")
        return (page.locator("#sigMemory").get_attribute("data-state"),
                page.evaluate("pulses[pulses.length - 1].palace.queue_pending"),
                page.evaluate("pulses[pulses.length - 1].activity.next_action.state"))
    (mem, queued, state), errors, _ = _open(fn)
    assert errors == []
    assert mem == "warn" and queued == 2684 and state == "ready"  # the delta was merged, not a replacement


def test_while_the_stream_speaks_nothing_is_polled_and_a_break_resumes_polling():
    def fn(page):
        page.evaluate(SPEAK, {"activity": IDLE, "readiness": READY, "tide": TIDE, "drone": DRONE,
                              "shadow": SEALED, "palace": HEALTHY, "event": None})
        page.wait_for_timeout(300)
        before = page.evaluate(COUNT, POLLED)
        page.wait_for_timeout(6500)                              # the old timers ran at 2.5 s and 5 s
        quiet = page.evaluate(COUNT, POLLED)
        page.evaluate("streams.find(x => x.url.indexOf('/api/pulse/events') !== -1).onerror(new Event('error'))")
        page.wait_for_timeout(4000)
        return before, quiet, page.evaluate(COUNT, POLLED)
    (before, quiet, after), errors, _ = _open(fn)
    assert errors == []
    assert quiet == before, (before, quiet)                      # not one request while the pulse is alive
    assert after["/api/activity"] > quiet["/api/activity"]       # the stream broke: the page polls again
