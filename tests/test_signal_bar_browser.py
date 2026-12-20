"""THE SIGNAL BAR — the top bar says what is going on (tower/static/signal-bar.js).

One row: the triad on the left, the cog on the far right, signals between.
A signal is quiet while all is well and speaks when something changed.
Harness settings (thinking level, livery) live in the cog."""
from __future__ import annotations

import time

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page

INIT = ("window.streams=[];window.EventSource=class{constructor(u){this.url=u;this.readyState=1;"
        "streams.push(this);}close(){this.readyState=2;}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")

IDLE = {"brain_busy": False, "drone_running": 0, "drone_waiting": 0, "pending_wake": False,
        "heartbeat": {"enabled": False}, "next_action": {"state": "ready", "owner": "none", "counts": {}}}
HEALTHY = {"drawers": 19250, "kg_active": 183, "queue_pending": 0, "queue_warn": False,
           "chroma_warn": False, "chroma_mb": 276.1}
SEALED = {"aedk_present": True, "continuous": True, "dirty": False,
          "last_push_at": time.time() - 30, "last_result": "ok"}
TOKENS = {"--bg": "#0d0d0f", "--amber": "#b8b0d8", "--amber-rgb": "184,176,216", "--panel": "#121217"}
SKINS = [{"id": "obsidian-gold", "name": "Obsidian Gold", "--bg": "#0a0908", "--amber": "#e8b878"},
         {"id": "starlight-silver", "name": "Starlight Silver", "--bg": "#0d0d0f", "--amber": "#b8b0d8"},
         {"id": "forest-moss", "name": "Forest Moss", "--bg": "#0a0f0a", "--amber": "#a8d8a8"}]


def _livery(args, method="GET"):
    if method == "POST":                                 # the choice: starlight silver
        return {"active_skin": "starlight-silver", "tokens": TOKENS}
    return {"skins": SKINS, "active": "obsidian-gold", "tokens": {"--amber": "#e8b878"}}


def _api(activity=IDLE, palace=HEALTHY, shadow=SEALED):
    return {
        "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}}, "/api/activity": activity,
        "/api/readiness": {"ready": True, "summary": "memory, dreams, tools and disk ready"},
        "/api/palace-stats": palace, "/api/sync/shadow": shadow,
        "/api/next-ui/livery": _livery,
    }


def _open(fn, viewport=(1280, 900), **kw):
    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        page.wait_for_selector("#sigMemory[data-state]")
        return fn(page)
    return open_page("chat.html", "/", wrapped, ctx={"body_version": "t", "shell_version": ""},
                     api=_api(**kw), viewport=viewport, init_script=INIT)


BAR = ['triadTabs', 'sigLead', 'headingField', 'sigMemory', 'sigVault', 'aeGear']
BOXES = """(() => Object.fromEntries(['triadTabs','sigLead','brainPill','headingField','dronePill',
  'sigMemory','sigVault','aeGear'].map(id => { const b = document.getElementById(id).getBoundingClientRect();
  return [id, {x: b.x, y: b.y, w: b.width, h: b.height, cy: b.y + b.height / 2, r: b.right}]; })))()"""


# ── the bar ────────────────────────────────────────────────────────────────

def test_one_row_triad_first_cog_last():
    def fn(page):
        return (page.evaluate(BOXES), page.evaluate("document.querySelector('.keybar').getBoundingClientRect().height"),
                page.evaluate("innerWidth"), page.locator("#thinkToggle").is_visible())
    (box, bar_h, vw, think_in_bar), errors, _ = _open(fn)
    assert errors == []
    centres = [box[k]["cy"] for k in BAR]
    assert max(centres) - min(centres) <= 3, centres            # one row
    assert bar_h <= 60                                          # was 111px
    order = sorted(BAR, key=lambda k: box[k]["x"])
    assert order[0] == "triadTabs" and order[1] == "sigLead" and order[-1] == "aeGear"
    assert box["sigLead"]["w"] >= 200                           # the lead chip has the room now
    assert vw - box["aeGear"]["r"] <= 20                        # the cog sits at the far right
    assert all(b["h"] >= 30 for b in box.values())
    assert think_in_bar is False                                # a setting, so it lives in the cog


def test_lead_chip_names_whose_move_it_is():
    read = lambda page: (page.locator("#sigLead").get_attribute("data-state"),
                         page.locator("#sigLead .sig-text").inner_text())
    (state, text), errors, _ = _open(read)
    assert errors == [] and (state, text) == ("idle", "Nothing waiting")
    waiting = dict(IDLE, next_action={"state": "waiting_user", "owner": "user", "counts": {"waiting_user": 1}})
    (state, text), _, _ = _open(lambda p: (p.wait_for_selector("#sigLead[data-state='you']"), read(p))[1],
                                activity=waiting)
    assert state == "you" and text.startswith("Your move")
    busy = dict(IDLE, brain_busy=True, next_action={"state": "working", "owner": "mind", "counts": {}})
    (state, text), _, _ = _open(lambda p: (p.wait_for_selector("#sigLead[data-state='mind']"), read(p))[1],
                                activity=busy)
    assert (state, text) == ("mind", "Mind working")


def test_memory_and_vault_are_quiet_until_something_needs_an_eye():
    read = lambda page: {k: (page.locator(f"#{k}").get_attribute("data-state"),
                             page.locator(f"#{k} .sig-text").inner_text(),
                             page.locator(f"#{k}").get_attribute("title"))
                         for k in ("sigMemory", "sigVault")}
    quiet, errors, _ = _open(read)
    assert errors == []
    assert quiet["sigMemory"][:2] == ("ok", "") and "19,250 drawers" in quiet["sigMemory"][2]
    assert quiet["sigVault"][:2] == ("ok", "")
    loud, _, _ = _open(
        lambda p: (p.wait_for_selector("#sigVault[data-state='warn']"), read(p))[1],
        palace=dict(HEALTHY, queue_pending=2684, queue_warn=True),
        shadow=dict(SEALED, dirty=True, last_push_at=time.time() - 2400))
    assert loud["sigMemory"][:2] == ("warn", "2,684 queued")
    assert loud["sigVault"][:2] == ("warn", "Unsealed")
    failed, _, _ = _open(lambda p: (p.wait_for_selector("#sigVault[data-state='bad']"), read(p))[1],
                         shadow=dict(SEALED, last_result="error: no route"))
    assert failed["sigVault"][:2] == ("bad", "Seal failed")


def test_the_brain_chip_carries_a_context_meter():
    def fn(page):
        page.evaluate("document.getElementById('ctxFill').style.height = '72%'")
        page.wait_for_function("document.getElementById('sigCtx').dataset.level === 'warn'")
        return page.evaluate("document.querySelector('#sigCtx b').style.width"), page.locator("#brainPill #sigCtx").count()
    (width, inside), errors, _ = _open(fn)
    assert errors == [] and width == "72%" and inside == 1


def test_the_state_reaches_the_tab_title_and_the_logos_flame():
    read = lambda page: (page.title(), page.evaluate("document.body.dataset.pulse"),
                         page.evaluate("getComputedStyle(document.querySelector('#mayaSidebar .ae-tile circle')).animationName"))
    (title, pulse, anim), errors, _ = _open(read)
    assert errors == []
    assert not title.startswith("●") and pulse == "idle" and anim == "none"     # quiet: a still flame
    waiting = dict(IDLE, next_action={"state": "waiting_user", "owner": "user", "counts": {"waiting_user": 1}})
    (title, pulse, anim), _, _ = _open(lambda p: (p.wait_for_selector("#sigLead[data-state='you']"), read(p))[1],
                                       activity=waiting)
    assert title.startswith("● Your move") and pulse == "you" and anim == "aeFlame"
    busy = dict(IDLE, brain_busy=True, next_action={"state": "working", "owner": "mind", "counts": {}})
    (title, pulse, anim), _, _ = _open(lambda p: (p.wait_for_selector("#sigLead[data-state='mind']"), read(p))[1],
                                       activity=busy)
    assert not title.startswith("●") and pulse == "mind" and anim == "aeFlame"   # the flame breathes


def test_the_brain_name_is_remembered_but_never_outranks_the_body():
    def fn(page):
        page.wait_for_function("document.getElementById('brainLabel').textContent.trim() === 'claude'")
        return (page.evaluate("localStorage.getItem('ae.brain')"),
                page.locator("#brainPill").get_attribute("data-unconfirmed"))
    (stored, unconfirmed), errors, _ = _open(fn)
    assert errors == [] and stored == "claude" and unconfirmed is None

    # a remembered name must give way when the body cannot name its brain
    def unknown(page):
        page.wait_for_function("/brain unknown/.test(document.getElementById('brainLabel').textContent)")
        return (page.evaluate("localStorage.getItem('ae.brain')"),
                page.locator("#brainPill").get_attribute("data-unconfirmed"))
    api = _api()
    api["/api/model"] = {"models": [], "catalogue": {}}
    (stored, unconfirmed), errors, _ = open_page(
        "chat.html", "/", unknown, ctx={"body_version": "t", "shell_version": ""}, api=api,
        viewport=(1280, 900), init_script=INIT + "try{localStorage.setItem('ae.brain','Remembered Brain')}catch(e){}")
    assert errors == []
    assert stored == "Remembered Brain" and unconfirmed is None        # shown as unknown, the memory untouched


def test_the_chips_name_the_endpoint_and_the_hover_tells_the_rest():
    def fn(page):
        page.wait_for_function("document.getElementById('brainLabel').textContent.trim() === 'claude'")
        page.wait_for_function("document.getElementById('droneLabel').textContent.trim() === 'nebius'")
        return page.evaluate("[document.getElementById('brainPill').title, document.getElementById('dronePill').title,"
                             " !!document.querySelector('#brainMark svg.ep-mark'), !!document.querySelector('#droneMark svg.ep-mark')]")
    api = _api()
    api["/api/drone"] = dict(api["/api/drone"], selected={"id": "flash", "model": "deepseek-ai/DeepSeek-V4", "source": "nebius"})
    (brain_t, drone_t, brain_mark, drone_mark), errors, _ = open_page(
        "chat.html", "/", fn, ctx={"body_version": "t", "shell_version": ""}, api=api,
        viewport=(1280, 900), init_script=INIT)
    assert errors == []
    assert "Claude X (claude-x) via claude" in brain_t and "/model" in brain_t, brain_t
    assert "deepseek-ai/DeepSeek-V4 via nebius" in drone_t and "/drone" in drone_t, drone_t
    assert brain_mark and drone_mark                                  # each endpoint shows its brand mark


def test_under_each_chip_one_line_says_where_the_words_go():
    def fn(page):
        page.wait_for_function("!document.getElementById('droneWhere').hidden && !document.getElementById('brainWhere').hidden")
        return page.evaluate("""(() => { const g = id => document.getElementById(id), r = id => g(id).getBoundingClientRect();
            return {brain: g('brainWhere').innerText, drone: g('droneWhere').innerText,
                    brainReach: g('brainWhere').dataset.reach, droneReach: g('droneWhere').dataset.reach,
                    under: r('brainWhere').top >= r('brainPill').bottom && r('droneWhere').top >= r('dronePill').bottom,
                    colours: [getComputedStyle(g('brainWhere')).color, getComputedStyle(g('droneWhere')).color],
                    title: g('brainPill').title, droneTitle: g('dronePill').title}; })()""")
    api = _api()
    api["/api/model"] = dict(api["/api/model"], words={"reach": "remote", "to": "Anthropic", "region": None, "source": None,
                                                       "line": "sent to Anthropic · region unknown"})
    api["/api/drone"] = dict(api["/api/drone"], selected={"id": "q", "model": "qwen3", "source": "local"},
                             words={"reach": "local", "line": "stays on this machine"})
    f, errors, _ = open_page("chat.html", "/", fn, ctx={"body_version": "t", "shell_version": ""}, api=api,
                             viewport=(1280, 900), init_script=INIT)
    assert errors == []
    assert "sent to Anthropic · region unknown" in f["brain"] and "stays on this machine" in f["drone"]
    assert (f["brainReach"], f["droneReach"]) == ("remote", "local") and f["under"]
    assert f["colours"][0] != f["colours"][1]                          # local and remote look different
    assert "Your words: sent to Anthropic · region unknown" in f["title"]
    assert "Your words: stays on this machine" in f["droneTitle"]


def test_no_line_is_shown_when_the_body_does_not_say():
    def fn(page):
        page.wait_for_function("document.getElementById('brainLabel').textContent.trim() === 'claude'")
        return page.evaluate("[document.getElementById('brainWhere').hidden, document.getElementById('droneWhere').hidden]")
    hidden, errors, _ = _open(fn)                                       # the stubs carry no `words`
    assert errors == [] and hidden == [True, True]


def test_a_click_on_the_runes_changes_the_livery():
    def fn(page):
        page.locator("#aeEngine .ae-engine-runes").click()
        page.wait_for_function("document.documentElement.dataset.livery === 'starlight-silver'")
        return page.evaluate("getComputedStyle(document.querySelector('#aeEngine .ae-engine-runes')).cursor")
    cursor, errors, calls = _open(fn)
    assert errors == [] and ("POST", "/api/next-ui/livery") in calls
    assert cursor == "default"                                         # an easter egg gives no hint


# ── the engine block ───────────────────────────────────────────────────────

def test_brain_and_drone_stand_at_the_foot_of_the_sidebar():
    def fn(page):
        return page.evaluate("""(() => { const g = id => document.getElementById(id).getBoundingClientRect();
            const side = g('mayaSidebar'), eng = g('aeEngine'), b = g('brainPill'), d = g('dronePill');
            const L = document.getElementById('brainLabel');
            return {inEngine: ['brainField', 'droneField'].every(id => document.getElementById('aeEngine').contains(document.getElementById(id))),
                    docked: document.body.classList.contains('ae-engine-docked'),
                    atFoot: side.bottom - eng.bottom <= 20, left: b.left >= side.left && b.right <= side.right && d.right <= side.right,
                    stacked: d.top >= b.bottom, sameWidth: Math.abs(b.width - d.width) <= 2, h: [b.height, d.height],
                    nameFits: L.scrollWidth <= L.clientWidth, name: L.textContent,
                    meta: document.getElementById('aeEngineMeta').innerText,
                    runes: document.querySelector('#aeEngine .ae-engine-runes').textContent,
                    runesInCog: document.querySelector('#aeMenu .ae-mrunes').textContent,
                    order: g('aeEngineMeta').top >= d.bottom}; })()""")
    f, errors, _ = _open(fn)
    assert errors == []
    assert f["inEngine"] and f["docked"] and f["atFoot"] and f["left"]
    assert f["stacked"] and f["sameWidth"] and all(h >= 34 for h in f["h"])
    assert f["name"] == "claude" and f["nameFits"]                    # the endpoint only; the model is in the hover
    assert "this machine" in f["meta"] and "vt" in f["meta"]         # where it lives, and its version
    assert f["runes"] == f["runesInCog"] and "導" in f["runes"]       # the signature, kept in both places
    assert f["order"]                                                # chips first, then the foot line


def test_the_brain_picker_opens_upward_and_still_switches():
    def fn(page):
        page.locator("#brainPill").click()
        page.wait_for_selector("#brainDrop.show")
        return page.evaluate("""(() => { const d = document.getElementById('brainDrop').getBoundingClientRect(),
            e = document.getElementById('aeEngine').getBoundingClientRect();
            return {above: d.bottom <= e.top + 1, onScreen: d.top >= 0 && d.left >= 0 && d.right <= innerWidth,
                    wide: d.width >= 300, picker: !!document.querySelector('#brainDrop #modelPicker'),
                    expanded: document.getElementById('brainPill').getAttribute('aria-expanded')}; })()""")
    f, errors, _ = _open(fn)
    assert errors == []
    assert f["above"] and f["onScreen"] and f["wide"] and f["picker"]


def test_on_a_phone_the_pickers_return_to_the_bar():
    def fn(page):
        return page.evaluate("""(() => ({inBar: ['brainField', 'droneField'].every(id => document.querySelector('.keybar').contains(document.getElementById(id))),
            docked: document.body.classList.contains('ae-engine-docked'),
            visible: ['brainPill', 'dronePill'].every(id => { const r = document.getElementById(id).getBoundingClientRect(); return r.width > 0 && r.left >= 0 && r.right <= innerWidth; })}))()""")
    f, errors, _ = _open(fn, viewport=(375, 812))
    assert errors == [] and f == {"inBar": True, "docked": False, "visible": True}


# ── the cog ────────────────────────────────────────────────────────────────

def test_the_cog_holds_the_harness_settings():
    def fn(page):
        page.locator("#aeGear").click()
        page.wait_for_selector("#aeHarness .think-item")
        levels = page.evaluate("[...document.querySelectorAll('#aeHarness .think-item')].map(b => [b.dataset.level, b.getAttribute('aria-checked')])")
        liveries = page.evaluate("[...document.querySelectorAll('#aeHarness .ae-livery')].map(b => [b.dataset.livery, b.getAttribute('aria-checked')])")
        menu = page.evaluate("(() => { const m = document.getElementById('aeMenu').getBoundingClientRect(), g = document.getElementById('aeGear').getBoundingClientRect(); return {right: innerWidth - m.right, below: m.top >= g.bottom, first: document.querySelector('#aeMenu .ae-harness').getBoundingClientRect().top < document.getElementById('aspKeys').getBoundingClientRect().top}; })()")
        page.locator("#aeHarness .think-item[data-level='low']").click()
        page.wait_for_timeout(300)
        return levels, liveries, menu, page.locator("#aeMenu").get_attribute("class")
    (levels, liveries, menu, cls), errors, calls = _open(fn)
    assert errors == []
    assert levels == [["off", "false"], ["low", "false"], ["medium", "true"]]
    assert liveries == [["obsidian-gold", "true"], ["starlight-silver", "false"], ["forest-moss", "false"]]
    assert menu["right"] <= 24 and menu["below"] and menu["first"]   # under the cog, settings first
    assert ("POST", "/api/thinking/level") in calls
    assert "show" in cls                                             # choosing a setting keeps the cog open


def test_choosing_a_livery_recolours_the_page_and_is_remembered():
    def fn(page):
        before = page.evaluate("getComputedStyle(document.body).backgroundColor")
        page.locator("#aeGear").click()
        page.locator("#aeHarness .ae-livery[data-livery='starlight-silver']").click()
        page.wait_for_function("document.documentElement.dataset.livery === 'starlight-silver'")
        return (before, page.evaluate("getComputedStyle(document.body).backgroundColor"),
                page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--amber').trim()"),
                page.evaluate("getComputedStyle(document.querySelector('.ae-tile rect')).fill"),
                page.evaluate("JSON.parse(localStorage.getItem('ae.livery')).id"),
                page.locator(".ae-livery[data-livery='starlight-silver']").get_attribute("aria-checked"))
    (before, after, amber, tile, stored, checked), errors, calls = _open(fn)
    assert errors == []
    assert before == "rgb(10, 9, 8)" and after == "rgb(13, 13, 15)"
    assert amber == "#b8b0d8" and tile == "rgb(184, 176, 216)"       # the logo tile wears it too
    assert stored == "starlight-silver" and checked == "true"
    assert ("POST", "/api/next-ui/livery") in calls


# ── responsive ─────────────────────────────────────────────────────────────

def test_phone_width_wraps_without_sideways_scroll():
    def fn(page):
        return (page.evaluate("document.documentElement.scrollWidth <= innerWidth"),
                page.evaluate("document.querySelector('.keybar').getBoundingClientRect().height"),
                page.evaluate(BOXES), page.evaluate("innerWidth"))
    (fits, bar_h, box, vw), errors, _ = _open(fn, viewport=(375, 812))
    assert errors == []
    assert fits and bar_h <= 150                                     # was 199px
    assert all(b["x"] >= 0 and b["r"] <= vw + 1 for b in box.values())
    assert abs(box["triadTabs"]["cy"] - box["aeGear"]["cy"]) <= 4    # triad and cog share the first row
    assert box["sigLead"]["y"] > box["triadTabs"]["y"]


def test_the_cog_opens_the_settings_door_which_no_pillar_shows():
    def fn(page):
        hidden = page.evaluate("document.querySelector('#mayaSidebar [data-door=settings_help]').hidden")
        page.locator("#aeGear").click()
        page.locator("#aeOpenSettings").click()
        page.wait_for_selector("#mayaViewSettings")
        return (hidden, page.locator("#aeMenu").get_attribute("class"),
                page.locator("#mayaViewSettings .mwc-title").first.inner_text())
    (hidden, cls, title), errors, _ = _open(fn)
    assert errors == []
    assert hidden is True                          # the sidebar never offers it
    assert "show" not in cls and title == "Settings & help"


def test_brain_dropdown_displays_live_limits_and_rolling_rpm_tpm_gauge():
    usage_payload = {
        "input": 2100,
        "cache_read": 118000,
        "cache_write": 0,
        "output": 300,
        "model": "gemini-4-argon",
        "lifetime": {
            "day": {"input": 5200871, "cache_read": 46283047, "cache_write": 0, "output": 354263, "calls": 586},
            "month": {"input": 211223983, "cache_read": 378574985, "cache_write": 0, "output": 2995094, "calls": 4952},
            "lifetime": {"input": 1057431534, "cache_read": 994246683, "cache_write": 20872020, "output": 6555720, "calls": 13918},
            "since": "2026-06-20",
            "rates": {
                "rpm_60s": 3,
                "tpm_60s": 345605,
                "peak_rpm_today": 9,
                "peak_tpm_today": 948599,
                "rpd_today": 586,
                "cache_hit_pct_today": 89.9,
                "max_prompt_today": 191776,
            },
            "limits": {
                "context_window": 1048576,
                "output_limit": 32768,
                "rpm_limit": 150,
                "tpm_limit": 2000000,
                "rpd_limit": 10000,
                "tier": "standard",
            },
        },
        "totals": {"input": 624187, "cache_read": 2670966, "cache_write": 0, "output": 16803, "calls": 43, "hit_calls": 35},
        "price": {"billing": "metered", "rate_per_1m": 2.0, "read_mult": 0.05, "write_mult": 1.0},
    }
    api = _api()
    api["/api/usage"] = usage_payload

    def fn(page):
        page.wait_for_selector("#sigLimitsGauge[data-ready=\"1\"]")
        page.locator("#brainPill").click()
        page.wait_for_selector("#brainDrop.show")
        return page.evaluate("(() => { const g = document.getElementById('sigLimitsGauge'); const p = document.getElementById('brainPill'); return { present: !!g, inDrop: document.getElementById('brainDrop').contains(g), text: g ? g.innerText : '', pillTitle: p ? p.getAttribute('title') : '', bars: g ? g.querySelectorAll('.sig-lg-bar b').length : 0 }; })()")

    res, errors, _ = open_page(
        "chat.html", "/", fn, ctx={"body_version": "t", "shell_version": ""},
        api=api, viewport=(1280, 900), init_script=INIT,
    )
    assert errors == []
    assert res["present"] and res["inDrop"]
    assert res["bars"] >= 3
    assert "3" in res["text"] and "150" in res["text"]          # RPM 3 / 150
    assert "345" in res["text"] or "346" in res["text"]         # TPM ~345.6k
    assert "89.9%" in res["text"] or "90%" in res["text"]       # Cache Hit %
    assert "586" in res["text"]                                 # RPD today
    assert "RPM" in res["pillTitle"] and "TPM" in res["pillTitle"]


# ── the cog holds setup and config, nothing else ───────────────────────────

LIVE = {"triad": {}}


SHELL_SCRIPTS = ["signal-bar.js", "signal-skills.js", "signal-rhythms.js"]


def _open_shell(fn, viewport=(1280, 900)):
    api = _api()
    api.update({"/api/next-ui/live": LIVE, "/api/status": {"report": "STATUS-REPORT"}})

    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        return fn(page)
    return open_page("chat.html", "/", wrapped, ctx={"body_version": "t", "shell_version": "", "signal_scripts": SHELL_SCRIPTS},
                     api=api, viewport=viewport, init_script=INIT)


SHOWN_ITEMS = "[...document.querySelectorAll('#aeMenu .ae-item')].filter(e => e.offsetParent !== null).map(e => e.id)"


def test_the_cog_holds_only_setup_and_config():
    def fn(page):
        page.locator("#aeGear").click()
        page.wait_for_selector("#aeMenu.show")
        labels = page.evaluate("[...document.querySelectorAll('#aeHarness .ae-hlabel')].map(e => e.textContent)")
        fits = page.evaluate("document.getElementById('aeMenu').getBoundingClientRect().bottom <= innerHeight")
        return page.evaluate(SHOWN_ITEMS), labels, fits
    for viewport in ((1280, 900), (375, 812)):
        (items, labels, fits), errors, _ = _open_shell(fn, viewport)
        assert errors == []
        assert items == ["aspKeys", "aeOpenSettings"], items
        assert labels == ["Thinking", "Livery"], labels
        assert fits, viewport                       # the whole cog fits on a phone screen


def test_what_left_the_cog_still_opens_from_its_own_page():
    def fn(page):
        got = {}
        page.locator("#triadTabs [data-pillar='mind']").click()
        got["no_identity_and_soul"] = page.locator("#mayaSidebar [data-door='your_mind']").count() == 0
        page.locator("#triadTabs [data-pillar='knowledge']").click()
        page.locator("#mayaViewSkills [data-open-view='lodge']").click()
        got["lodge"] = page.evaluate("document.getElementById('skillsOvl').classList.contains('open')")
        page.locator("#skillsClose").click()
        page.locator("#aeGear").click()
        page.locator("#aeOpenSettings").click()
        page.locator("#mayaViewSettings [data-open-view='feedback']").click()
        got["feedback"] = page.evaluate("document.getElementById('feedbackOvl').classList.contains('open')")
        page.evaluate("document.getElementById('feedbackOvl').classList.remove('open')")
        page.locator("#mayaViewSettings [data-open-view='status']").click()
        page.wait_for_function("document.getElementById('thread').textContent.indexOf('STATUS-REPORT') >= 0")
        got["status"] = page.evaluate("document.getElementById('mayaWorkspaceCanvas').hidden")
        return got
    got, errors, _ = _open_shell(fn)
    assert errors == []
    assert got == {"no_identity_and_soul": True, "lodge": True, "feedback": True,
                   "status": True}, got
