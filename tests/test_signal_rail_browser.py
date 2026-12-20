"""THE ACTIVITY RAIL, DRAWN — every running thing gets one row in the sidebar,
fed by the page's one pulse; the bar keeps whose move it is and the heading.
Invented data only."""
from __future__ import annotations

import time

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page

SCRIPTS = ["signal-bar.js", "signal-adjudicator.js", "signal-background.js", "signal-heading.js",
           "signal-now.js", "signal-pulse.js", "signal-rail.js", "signal-ticker.js"]
INIT = ("window.__es=[];window.EventSource=class{constructor(u){this.url=u;this.readyState=1;window.__es.push(this);}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
SEND = """(snap) => { for (const es of window.__es) if (es.url.indexOf('/api/pulse/events') === 0 && es.onmessage)
    es.onmessage({data: JSON.stringify(snap)}); }"""
LOSE = "() => { for (const es of window.__es) if (es.url.indexOf('/api/pulse/events') === 0 && es.onerror) es.onerror(); }"
ROW = """(key) => { const r = document.querySelector('#aeRail [data-key="' + key + '"]'); if (!r) return null;
    return {state: r.dataset.state, name: r.querySelector('.rl-name').textContent, time: r.querySelector('.rl-time').textContent,
            sub: r.querySelector('.rl-sub').textContent, lane: r.closest('.rl-lane').dataset.lane,
            hist: [...r.querySelectorAll('.rl-hist li')].map(li => li.textContent)}; }"""
SHOWN = "(id) => { const e = document.getElementById(id); return !!e && getComputedStyle(e).display !== 'none'; }"


def _now():
    return time.time()


def _iso(ago):
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(_now() - ago))


def _activity(**over):
    a = {"brain_busy": True, "background": [], "active_channels": ["heartbeat"], "drone_running": 1, "drone_waiting": 0,
         "next_action": {"state": "working", "owner": "mind", "counts": {}},
         "heartbeat": {"enabled": True, "interval": 30, "started_at": _now() - 1260, "topic": "check the convoy"},
         "pending_wake": True}
    a.update(over)
    return a


TIDE = {"at_work": 1, "stalled": 1, "stall_s": 900, "groups": [
    {"convoy": None, "elapsed_s": 412, "lanes": [{"id": "job-a", "state": "running", "steps": 7, "max_steps": 20, "task": "Port the recall"}]},
    {"convoy": None, "elapsed_s": 1385, "lanes": [{"id": "job-b", "state": "stalled", "steps": 3, "max_steps": 20,
                                                   "silent_s": 1080, "task": "Summarise the ledger"}]}]}
def _adjudicator():
    return {"mode": "delegate", "provider": {"key": True}, "today": {"cleared": 4, "refused": 1},
            "recent": [{"ts": _iso(120), "outcome": "refused", "command": "rm -rf ~/.mempalace"},
                       {"ts": _iso(4000), "outcome": "cleared", "command": "pip install -r requirements.txt"}]}


READY = {"ready": False, "checks": [{"name": "memory", "ok": False, "detail": "palace lock wedged (busy)"}]}


def _snap(**over):
    s = {"activity": _activity(), "tide": TIDE, "drone": DRONE, "readiness": READY, "shadow": {},
         "palace": {"drawers": 10, "kg_active": 2, "queue_pending": 0, "chroma_warn": False}, "event": None,
         "now": None, "approvals": {"pending": [], "closed": []}, "adjudicator": _adjudicator()}
    s.update(over)
    return s


API = {"/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
       "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []}, "/api/thinking/level": LEVEL,
       "/api/thinking": {"on": True}, "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
       "/api/cascade/summary": {"counts": {}}, "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
       "/api/adjudicator": {"mode": "shadow", "recent": [], "today": {}}}


def _open(fn, width=1440):
    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        page.wait_for_selector("#aeRail")
        return fn(page)
    return open_page("chat.html", "/", wrapped, ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS},
                     api=API, viewport=(width, 900), init_script=INIT)


def test_wide_the_rail_docks_in_the_sidebar_and_the_bar_keeps_only_the_turn_and_the_heading():
    def fn(page):
        page.evaluate(SEND, _snap(now={"id": "c1", "palace": {"act": "search", "wing": "w", "room": "r"},
                                       "started": _now() - 5, "at": _now()}))
        page.wait_for_selector('#aeRail [data-key="turn"]')
        return ({i: page.evaluate(SHOWN, i) for i in ("sigLead", "headingField", "sigNow", "sigAdj", "tideChip", "sigMemory", "sigVault")},
                page.evaluate("document.getElementById('aeRail').parentNode.id"),
                page.evaluate("[...document.querySelectorAll('#aeRail .rl-lane')].map(l => l.dataset.lane)"),
                page.evaluate("window.__es.map(e => e.url.split('?')[0])"))
    (shown, parent, lanes, streams), errors, _ = _open(fn)
    assert errors == []
    assert parent == "mayaSidebar" and lanes == ["mind", "drones", "background"]
    assert shown["sigLead"] and shown["headingField"]
    assert not any(shown[i] for i in ("sigNow", "sigAdj", "tideChip", "sigMemory", "sigVault"))
    assert streams.count("/api/pulse/events") == 1            # the rail opens no stream of its own


def test_narrow_the_sidebar_is_a_drawer_so_the_chips_stay_in_the_bar():
    def fn(page):
        page.evaluate(SEND, _snap())
        page.wait_for_selector('#aeRail [data-key="hb"]')
        return page.evaluate("document.body.classList.contains('ae-rail-docked')"), page.evaluate(SHOWN, "sigMemory")
    (docked, memory), errors, _ = _open(fn, width=800)
    assert errors == [] and docked is False and memory is True


def test_the_heartbeat_and_an_armed_wake_show_while_a_turn_runs():
    def fn(page):
        page.evaluate(SEND, _snap(activity=_activity(active_channels=["tower"])))
        page.wait_for_selector('#aeRail [data-key="hb"]')
        return page.evaluate(ROW, "turn"), page.evaluate(ROW, "hb"), page.evaluate(ROW, "wake")
    (turn, hb, wake), errors, _ = _open(fn)
    assert errors == []
    assert turn["state"] == "run" and turn["name"] == "Turn · tower"
    assert hb["state"] == "wait" and hb["sub"] == "every 30 min · check the convoy"
    assert hb["time"].startswith("8:") or hb["time"].startswith("9:")    # 30 min minus 21 min gone
    assert wake["state"] == "wait" and wake["name"] == "Wake armed"


def test_a_palace_call_that_does_not_answer_turns_the_turn_row_amber():
    def fn(page):
        quick = _snap(now={"id": "c1", "palace": {"act": "search", "wing": "w", "room": "r"}, "started": _now() - 5, "at": _now()})
        page.evaluate(SEND, quick)
        page.wait_for_function("document.querySelector('#aeRail [data-key=turn]').dataset.state === 'run'")
        first = page.evaluate(ROW, "turn")
        slow = _snap(now={"id": "c2", "palace": {"act": "search", "wing": "w", "room": "r"}, "started": _now() - 134, "at": _now()})
        page.evaluate(SEND, slow)
        page.wait_for_function("document.querySelector('#aeRail [data-key=turn]').dataset.state === 'warn'")
        stuck = page.evaluate(ROW, "turn")
        page.evaluate(SEND, _snap(now=None))
        page.wait_for_function("document.querySelector('#aeRail [data-key=turn]').dataset.state === 'run'"
                               " && document.querySelector('#aeRail [data-key=turn] .rl-sub').textContent === 'the mind is working'")
        return first, stuck, page.evaluate(ROW, "turn")
    (first, stuck, after), errors, _ = _open(fn)
    assert errors == []
    assert first["sub"] == "palace search · w / r"
    assert stuck["sub"] == "no answer · palace search · w / r" and stuck["time"].startswith("2:1")
    assert after["hist"][0].endswith("palace search · w / r · " + after["hist"][0].split(" · ")[-1])


def test_each_drone_job_gets_a_row_and_a_stall_reads_red():
    def fn(page):
        page.evaluate(SEND, _snap())
        page.wait_for_selector('#aeRail [data-key="drone:job-b"]')
        return (page.evaluate(ROW, "drone:job-a"), page.evaluate(ROW, "drone:job-b"),
                page.evaluate("document.querySelector('#aeRail [data-lane=drones] .rl-count').textContent"))
    (a, b, count), errors, _ = _open(fn)
    assert errors == []
    assert a["lane"] == "drones" and a["state"] == "run" and a["name"] == "Port the recall" and a["sub"] == "step 7 / 20"
    assert b["state"] == "bad" and b["sub"] == "no activity for 18 min · step 3"
    assert count == "1 at work · 1 stalled"


def test_a_drone_pass_is_claimed_never_green():
    tide = {"at_work": 0, "stalled": 0, "groups": [{"convoy": None, "elapsed_s": 60, "lanes": [
        {"id": "job-c", "state": "done", "steps": 9, "max_steps": 20, "verdict": "pass", "task": "t"}]}]}
    def fn(page):
        page.evaluate(SEND, _snap(tide=tide))
        page.wait_for_selector('#aeRail [data-key="drone:job-c"]')
        return page.evaluate(ROW, "drone:job-c")
    row, errors, _ = _open(fn)
    assert errors == [] and row["state"] == "warn" and row["sub"].startswith("claimed · pass")


def test_jev_reads_from_the_pulse_and_keeps_its_trail():
    def fn(page):
        page.evaluate(SEND, _snap())
        page.wait_for_selector('#aeRail [data-key="jev"]')
        return page.evaluate(ROW, "jev")
    jev, errors, _ = _open(fn)
    assert errors == []
    assert jev["state"] == "bad" and jev["name"] == "Jev · delegate" and jev["sub"] == "1 refused · last 10 min"
    assert [h[5:] for h in jev["hist"]] == ["refused · rm -rf ~/.mempalace", "cleared · pip install -r requirements.txt"]


def test_a_wedged_palace_is_named_in_the_background_lane():
    def fn(page):
        page.evaluate(SEND, _snap())
        page.wait_for_selector('#aeRail [data-key="palace"]')
        return page.evaluate(ROW, "palace")
    row, errors, _ = _open(fn)
    assert errors == [] and row["lane"] == "background" and row["state"] == "bad" and row["sub"] == "palace lock wedged (busy)"


def test_a_rhythm_has_its_stop_and_its_row_stays_after_it_finishes():
    dreamer = [{"channel": "reflection", "name": "Dreamer", "turn_id": "bg-1"}]
    posts = []
    def fn(page):
        page.evaluate(SEND, _snap(activity=_activity(background=[])))
        page.wait_for_selector('#aeRail [data-key="turn"]')
        page.evaluate(SEND, _snap(activity=_activity(background=dreamer)))
        page.wait_for_selector('#aeRail [data-key="bg:reflection"]')
        running = page.evaluate(ROW, "bg:reflection")
        page.click('#aeRail [data-key="bg:reflection"] .rl-main')
        page.on("request", lambda r: posts.append((r.url, r.post_data)) if r.method == "POST" else None)
        page.click('#aeRail [data-key="bg:reflection"] .rl-act.stop')
        page.wait_for_timeout(200)
        page.evaluate(SEND, _snap(activity=_activity(background=[])))
        page.wait_for_function("document.querySelector('#aeRail [data-key=\"bg:reflection\"]').dataset.state === 'done'")
        return running, page.evaluate(ROW, "bg:reflection")
    (running, done), errors, _ = _open(fn)
    assert errors == []
    assert running["state"] == "run" and running["name"] == "Dreamer at work" and running["time"].startswith("0:0")
    assert any("/api/chat/halt" in u and '"bg-1"' in (d or "") for u, d in posts)
    assert done["name"] == "Dreamer" and done["sub"].startswith("stopped")
    assert done["hist"][0][5:].startswith("stopped") and done["hist"][1][5:] == "started"


def test_when_the_pulse_is_lost_the_rail_says_so():
    def fn(page):
        page.evaluate(SEND, _snap())
        page.wait_for_selector('#aeRail [data-key="turn"]')
        page.evaluate(LOSE)
        page.wait_for_function("document.getElementById('aeRail').dataset.feed === 'lost'")
        return page.evaluate("document.querySelector('#aeRail .rl-feed').textContent")
    text, errors, _ = _open(fn)
    assert errors == [] and text.startswith("Live feed lost")


def test_heartbeat_uses_unified_next_in_over_started_at_modulus():
    hb = {"enabled": True, "interval": 30, "started_at": _now() - 1260, "next_in": 95, "topic": "check the convoy"}

    def fn(page):
        page.evaluate(SEND, _snap(activity=_activity(active_channels=["tower"], heartbeat=hb)))
        page.wait_for_selector('#aeRail [data-key="hb"]')
        return page.evaluate(ROW, "hb")
    row, errors, _ = _open(fn)
    assert errors == []
    assert row["state"] == "wait"
    assert row["time"].startswith("1:3"), f"expected unified next_in ~1:35, got {row['time']!r}"


def test_practice_turns_show_shelf_copy_practice_slug_and_routines_action():
    practices = [
        {"channel": "practice:dreamer-evening", "name": "Dreamer", "turn_id": "bg-p1"},
        {"channel": "practice:steward-morning", "name": "Steward", "turn_id": "bg-p2"},
    ]

    def fn(page):
        page.evaluate(SEND, _snap(activity=_activity(background=[])))
        page.wait_for_selector('#aeRail [data-key="turn"]')
        page.evaluate(SEND, _snap(activity=_activity(background=practices)))
        page.wait_for_selector('#aeRail [data-key="bg:practice:dreamer-evening"]')
        page.wait_for_selector('#aeRail [data-key="bg:practice:steward-morning"]')
        d_row = page.evaluate(ROW, "bg:practice:dreamer-evening")
        s_row = page.evaluate(ROW, "bg:practice:steward-morning")
        d_acts = page.evaluate(
            "[...document.querySelectorAll('#aeRail [data-key=\"bg:practice:dreamer-evening\"] .rl-acts button')]"
            ".map(b => b.textContent)"
        )
        s_acts = page.evaluate(
            "[...document.querySelectorAll('#aeRail [data-key=\"bg:practice:steward-morning\"] .rl-acts button')]"
            ".map(b => b.textContent)"
        )
        return d_row, s_row, d_acts, s_acts
    (d_row, s_row, d_acts, s_acts), errors, _ = _open(fn)
    assert errors == []
    assert d_row["state"] == "run" and d_row["name"] == "Dreamer at work"
    assert "reflecting" in d_row["sub"] and "keeping the books" not in d_row["sub"]
    assert "dreamer-evening" in d_row["sub"]
    assert s_row["state"] == "run" and s_row["name"] == "Steward at work"
    assert "keeping the books" in s_row["sub"] and "steward-morning" in s_row["sub"]
    assert "Open routines" in d_acts and "Open routines" in s_acts


def test_rail_dock_breakpoint_is_exact_complement_of_sidebar_drawer_media_query():
    from pathlib import Path

    def fn(page):
        page.evaluate(SEND, _snap())
        page.wait_for_selector('#aeRail [data-key="hb"]')
        return page.evaluate("document.body.classList.contains('ae-rail-docked')")
    docked_860, err_860, _ = _open(fn, width=860)
    docked_861, err_861, _ = _open(fn, width=861)
    assert err_860 == [] and err_861 == []
    assert docked_860 is False and docked_861 is True
    src = (Path(__file__).resolve().parents[1] / "tower" / "static" / "signal-rail.js").read_text(encoding="utf-8")
    assert "(min-width: 861px)" not in src
    assert "(max-width: 860px)" in src

