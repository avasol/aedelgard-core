"""THE CALL IN HAND, DRAWN — a wait counts down in the bar and in its chat step;
a palace act lights the rooms that answered. Only what the events carry is shown."""
from __future__ import annotations

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page

SCRIPTS = ["signal-bar.js", "signal-now.js"]
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;window.AE_NOW_MS=400;")
API = {
    "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
    "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
    "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
    "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
    "/api/cascade/summary": {"counts": {}},
    "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
}
# what the chat does on tool_start: it announces, then adds its running step
TOOL = """(ev) => { window.dispatchEvent(new CustomEvent('ae:tool', {detail: ev}));
    if (ev.type === 'tool_start') { const d = document.createElement('details'); d.className = 'step';
        d.innerHTML = '<summary><span class="spin"></span> step</summary><pre></pre>'; document.body.appendChild(d); }
    else { const s = document.querySelector('details.step .spin'); if (s) s.remove(); } }"""
PULSE = "(now) => window.dispatchEvent(new CustomEvent('ae:pulse', {detail: {now: now}}))"
READ = """(() => { const c = document.getElementById('sigNow'), l = document.getElementById('sigLead').getBoundingClientRect(),
    r = c.getBoundingClientRect(), s = document.querySelector('details.step .now-strip');
    return {shown: !c.hidden && r.width > 0, text: c.dataset.text || '', kind: c.dataset.kind || '', title: c.title,
            afterLead: r.left >= l.right - 1, strip: s ? s.textContent : null,
            lit: [...document.querySelectorAll('.now-room.lit')].map(e => e.textContent),
            bar: !!document.querySelector('details.step .now-bar i')}; })()"""


def _open(fn):
    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        page.wait_for_function("!!document.getElementById('sigNow')")
        return fn(page)
    return open_page("chat.html", "/", wrapped, ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS},
                     api=API, viewport=(1280, 900), init_script=INIT)


def test_a_timer_counts_down_in_the_bar_and_in_its_step():
    def fn(page):
        quiet = page.evaluate(READ)
        page.evaluate(TOOL, {"type": "tool_start", "name": "run_shell", "wait": {"kind": "exact", "seconds": 500, "budget": 600}})
        page.wait_for_function("!document.getElementById('sigNow').hidden")
        first = page.evaluate(READ)
        page.wait_for_function("document.getElementById('sigNow').dataset.text !== %r" % first["text"])
        later = page.evaluate(READ)
        page.evaluate(TOOL, {"type": "tool_done", "name": "run_shell"})
        page.wait_for_function("document.getElementById('sigNow').hidden")
        return quiet, first, later, page.evaluate(READ)
    (quiet, first, later, done), errors, calls = _open(fn)
    assert errors == [] and quiet["shown"] is False
    assert first["shown"] and first["kind"] == "wait" and first["afterLead"] and first["bar"]
    assert first["text"] in ("Waiting · 8:20 left", "Waiting · 8:19 left") and "stops this command at 10:00" in first["title"]
    assert later["text"] != first["text"] and later["text"].startswith("Waiting · 8:1")
    assert done["shown"] is False and done["strip"].startswith("waited 0:0")
    assert not [c for c in calls if "/api/pulse" not in c[1] and c[0] == "POST"]          # it asks the body nothing


def test_an_open_wait_counts_up_against_the_budget_and_a_lower_bound_says_so():
    def fn(page):
        page.evaluate(TOOL, {"type": "tool_start", "name": "run_shell", "wait": {"kind": "open", "seconds": None, "budget": 600}})
        page.wait_for_function("!document.getElementById('sigNow').hidden")
        open_ = page.evaluate(READ)
        page.evaluate(TOOL, {"type": "tool_done", "name": "run_shell"})
        page.evaluate(TOOL, {"type": "tool_start", "name": "run_shell", "wait": {"kind": "at_least", "seconds": 30, "budget": 600}})
        page.wait_for_function("(document.getElementById('sigNow').dataset.text || '').indexOf('at least') > 0")
        return open_, page.evaluate(READ)
    (open_, least), errors, _ = _open(fn)
    assert errors == []
    assert open_["text"] == "Waiting on a condition · 0:00 · stops at 10:00"
    assert least["text"] == "Waiting · at least 0:30 · 0:00 so far"


def test_a_palace_search_lights_the_rooms_that_answered():
    start = {"type": "tool_start", "name": "palace_search", "palace": {"act": "search", "wing": "agent", "room": "decisions"}}
    done = {"type": "tool_done", "name": "palace_search", "palace": {"act": "search", "ok": True, "hits": 3, "rooms": [
        {"wing": "agent", "room": "decisions", "n": 2}, {"wing": "agent", "room": "people", "n": 1}]}}

    def fn(page):
        page.evaluate(TOOL, start)
        page.wait_for_function("!document.getElementById('sigNow').hidden")
        during = page.evaluate(READ)
        page.evaluate(TOOL, done)
        page.wait_for_function("(document.getElementById('sigNow').dataset.text || '').indexOf('drawers') > 0")
        after = page.evaluate(READ)
        page.wait_for_function("document.getElementById('sigNow').hidden")
        page.evaluate(TOOL, start)
        page.wait_for_function("!document.getElementById('sigNow').hidden")
        page.evaluate(TOOL, {"type": "tool_done", "name": "palace_search", "palace": {"act": "search", "ok": True, "hits": 0, "rooms": []}})
        page.wait_for_function("(document.getElementById('sigNow').dataset.text || '').indexOf('nothing') > 0")
        empty = page.evaluate(READ)
        page.evaluate(TOOL, start)
        page.wait_for_function("(document.getElementById('sigNow').dataset.text || '').indexOf('searching') > 0")
        page.evaluate(TOOL, {"type": "tool_done", "name": "palace_search", "palace": {"act": "search", "ok": False, "hits": 0, "rooms": []}})
        page.wait_for_function("(document.getElementById('sigNow').dataset.text || '').indexOf('failed') > 0")
        return during, after, empty, page.evaluate(READ)
    (during, after, empty, failed), errors, _ = _open(fn)
    assert errors == []
    assert during["kind"] == "palace" and during["text"] == "Palace · searching agent / decisions" and during["lit"] == []
    assert after["text"] == "Palace · 3 drawers from 2 rooms" and after["lit"] == ["agent / decisions2", "agent / people1"]
    assert empty["text"] == "Palace · nothing found" and failed["text"] == "Palace · the search failed"


def test_a_page_that_was_not_listening_is_told_by_the_pulse():
    def fn(page):
        page.evaluate(PULSE, {"id": "t1", "name": "run_shell", "started": 1000.0, "at": 1100.0,
                              "wait": {"kind": "exact", "seconds": 500, "budget": 600}})
        page.wait_for_function("!document.getElementById('sigNow').hidden")
        mid = page.evaluate(READ)
        page.evaluate(PULSE, None)
        page.wait_for_function("document.getElementById('sigNow').hidden")
        page.evaluate("window.dispatchEvent(new CustomEvent('ae:pulse', {detail: {activity: {}}}))")   # other news changes nothing
        return mid, page.evaluate(READ)
    (mid, gone), errors, _ = _open(fn)
    assert errors == []
    assert mid["text"] in ("Waiting · 6:40 left", "Waiting · 6:39 left")          # 100 of the 500 seconds had passed
    assert gone["shown"] is False


def test_a_budget_run_counts_up_against_timeout_and_labels_ran_on_done():
    def fn(page):
        page.evaluate(TOOL, {"type": "tool_start", "name": "run_shell",
                             "wait": {"kind": "budget", "seconds": None, "budget": 2400}})
        page.wait_for_function("!document.getElementById('sigNow').hidden")
        running = page.evaluate(READ)
        page.evaluate(TOOL, {"type": "tool_done", "name": "run_shell"})
        page.wait_for_function("document.getElementById('sigNow').hidden")
        done = page.evaluate(READ)
        # Reconnect mid-run via pulse (534s elapsed = 8:54 of 40:00)
        page.evaluate(PULSE, {"id": "t5", "name": "run_shell", "started": 1000.0, "at": 1534.0,
                              "wait": {"kind": "budget", "seconds": None, "budget": 2400}})
        page.wait_for_function("!document.getElementById('sigNow').hidden")
        mid = page.evaluate(READ)
        return running, done, mid
    (running, done, mid), errors, _ = _open(fn)
    assert errors == []
    assert running["shown"] and running["kind"] == "wait" and running["bar"]
    assert running["text"] in ("Running · 0:00 / 40:00", "Running · 0:01 / 40:00")
    assert "40:00 timeout" in running["title"] and "stops this command at 40:00" in running["title"]
    assert done["shown"] is False and done["strip"].startswith("ran 0:0")
    assert mid["text"] in ("Running · 8:54 / 40:00", "Running · 8:55 / 40:00")
