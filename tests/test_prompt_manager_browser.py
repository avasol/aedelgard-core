"""THE PROMPT MANAGER in the browser (tower/static/signal-prompt.js).

The page is fed by a real Tower on a synthetic body (tests/_prompt_body.py),
so what is drawn is checked against what that body really assembles."""
from __future__ import annotations

import json

from _fidelity import DRONE, LEVEL, MODEL, history
from _prompt_body import make_tower
from _tower_page import open_page

SCRIPTS = ["signal-bar.js", "signal-prompt.js", "signal-markdown.js"]
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")


def _open(fn, viewport=(1360, 950), model=MODEL, drone=DRONE, budgets=None, init=""):
    root, memory, client = make_tower()
    if budgets:
        (root / "config" / "prompt_budget.json").write_text(json.dumps({"layers": budgets}), encoding="utf-8")
    texts = {lid: client.get(f"/api/prompt/layer/{lid}").get_json() for lid in ("soul", "constitution", "tools", "all")}

    def layers(args, method="GET"):
        if method == "POST":                      # the test only ever applies RAW
            return client.post("/api/prompt/layers", json={"quickset": "raw"}).get_json()
        return {}

    def inspector(args, method="GET"):
        if method == "POST":                      # arm, then let the body make its next call
            client.post("/api/next-ui/inspector", json={"action": "arm", "ttl_seconds": 300})
            memory.build_system_blocks(volatile_tail=True)
        return client.get("/api/next-ui/inspector").get_json()

    api = {
        "/api/history": {"history": history()}, "/api/model": model, "/api/drone": drone,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
        "/api/prompt/anatomy": lambda args: client.get("/api/prompt/anatomy").get_json(),
        "/api/prompt/layers": layers,
        "/api/next-ui/inspector": inspector,
        "/api/mind/file": lambda args: client.get("/api/mind/file?area=" + args.get("area", "") + "&name=" + args.get("name", "")).get_json(),
    }
    api.update({f"/api/prompt/layer/{lid}": body for lid, body in texts.items()})

    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        # the door sits in a drawer on a phone: open it the way the page's own code does
        page.evaluate("document.querySelector(\"#mayaSidebar [data-door='prompt_studio']\").click()")
        page.wait_for_selector("#pmBar .pm-seg")
        return fn(page)
    result = open_page("chat.html", "/", wrapped, ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS},
                       api=api, viewport=viewport, init_script=INIT + init)
    return result, client.get("/api/prompt/anatomy").get_json(), memory


WIDTHS = "Object.fromEntries([...document.querySelectorAll('#pmBar .pm-seg')].map(s => [s.dataset.id, s.getBoundingClientRect().width]))"
ROWS = ("Object.fromEntries([...document.querySelectorAll('#pmList .pm-item')].map(r => [r.dataset.id, "
        "r.querySelector('.n.ch').firstChild.textContent]))")


def test_the_bar_is_drawn_to_scale_from_what_the_body_assembles():
    def fn(page):
        return page.evaluate(WIDTHS), page.evaluate(ROWS), page.locator("#promptManager").inner_text()
    ((w, rows, text), errors, _), a, memory = _open(fn)
    assert errors == []
    chars = {r["id"]: r["chars"] for r in a["layers"]}
    assert rows["constitution"] == f"{chars['constitution']:,}" and rows["soul"] == f"{chars['soul']:,}"
    assert abs(w["constitution"] / w["soul"] - chars["constitution"] / chars["soul"]) < 0.25 * chars["constitution"] / chars["soul"]
    assert w["extensions"] == 0                                 # a layer with nothing to say takes no room
    assert f"{a['totals']['stable_chars'] + a['totals']['dynamic_chars'] + a['tools']['chars']:,}" not in ("", None)
    assert "1400 tokens" not in text and "1850" not in text     # the typed-in numbers are gone
    assert "9,200" in text                                      # the provider's own count for the last call
    assert a["totals"]["stable_chars"] == len(memory.build_stable_text())


def test_every_token_figure_is_marked_as_an_estimate_and_states_its_basis():
    def fn(page):
        return (page.evaluate("[...document.querySelectorAll('#pmList .pm-item .n:not(.ch)')].map(n => n.firstChild.textContent)"),
                page.locator("#pmList + .pm-note").inner_text())
    ((tokens, note), errors, _), a, _ = _open(fn)
    assert errors == []
    assert tokens and all(t.startswith("≈") or t == "—" for t in tokens)
    assert "characters / 4" in note and str(a["calibration"]["ratio"]) in note


def test_a_layer_can_be_read_and_the_whole_prompt_downloaded():
    def fn(page):
        page.locator("#pmBar .pm-seg[data-id='soul']").click()
        page.wait_for_function("document.getElementById('pmText').textContent.indexOf('# Soul') === 0")
        return (page.locator("#pmInspTitle").inner_text(), page.locator("#pmText").inner_text(),
                page.locator("#pmDownloadAll").get_attribute("href"), page.locator("#pmCopyLayer").count(),
                page.locator("#pmList .pm-item[data-id='constitution'] .pm-switch").count(),
                page.locator("#pmList .pm-item[data-id='soul'] .pm-switch").get_attribute("aria-checked"))
    ((title, text, href, copy, locked_switch, soul_on), errors, _), _, _ = _open(fn)
    assert errors == []
    assert title == "Persona" and text.startswith("# Soul")
    assert href == "/api/prompt/download" and copy == 1
    assert locked_switch == 0 and soul_on == "true"             # the constitution has no switch at all


def test_a_layer_that_is_one_file_opens_that_file_read_only():
    def fn(page):
        page.locator("#pmBar .pm-seg[data-id='soul']").click()
        page.locator("#pmOpenFile").click()
        page.wait_for_selector(".aemd-panel")
        opened = (page.locator(".aemd-name").inner_text(), page.locator(".aemd-panel").inner_text())
        page.locator("[aria-label='Close the reader']").click()
        page.wait_for_selector(".aemd-panel", state="detached")
        page.locator("#pmList .pm-item[data-id='skills_index']").click()   # skills/ is a folder: no file to open
        return opened, page.locator("#pmOpenFile").count()
    (((name, text), folder_button), errors, _), _, _ = _open(fn)
    assert errors == []
    assert name == "SOUL.md" and "Soul" in text
    assert folder_button == 0


def test_a_quickset_is_previewed_then_applied_or_discarded():
    def fn(page):
        before = page.evaluate(WIDTHS)
        page.locator("[data-quickset='raw']").click()
        page.wait_for_selector("#pmPending")
        page.wait_for_function("document.querySelector('#pmBar .pm-seg[data-id=\"soul\"]').getBoundingClientRect().width < 0.5")
        staged = (page.locator("#pmPending").inner_text(), page.locator("#pmCacheChip").get_attribute("class"))
        page.locator("#pmDiscard").click()
        page.wait_for_function("!document.getElementById('pmPending')")
        page.wait_for_function("document.querySelector('#pmBar .pm-seg[data-id=\"soul\"]').getBoundingClientRect().width > 1")
        page.locator("[data-quickset='raw']").click()
        page.locator("#pmApply").click()
        page.wait_for_function("!document.getElementById('pmPending')")
        return before, staged, page.locator(".pm-set[aria-pressed='true']").get_attribute("data-quickset")
    ((before, (pending, chip), pressed), errors, calls), a, memory = _open(fn)
    assert errors == []
    assert before["soul"] > 1
    assert "RAW" in pending and "writes about" in pending and "warn" in chip
    assert ("POST", "/api/prompt/layers") in calls and pressed == "raw"
    assert a["active_quickset"] == "raw" and "# Soul" not in memory.build_stable_text()


def test_it_fits_a_phone():
    def fn(page):
        return page.evaluate("document.documentElement.scrollWidth - innerWidth"), page.locator("#pmBar").bounding_box()["width"]
    ((over, bar), errors, _), _, _ = _open(fn, viewport=(375, 812))
    assert errors == [] and over <= 0 and bar > 250



def test_the_request_inspector_keeps_exactly_what_the_next_call_assembles():
    def fn(page):
        page.wait_for_selector("#pmArm")
        idle = page.locator("#pmCapture").inner_text()
        page.locator("#pmArm").click()
        page.wait_for_selector("#pmCaptureNote")
        return idle, page.locator("#pmCaptureNote").inner_text(), page.locator("#pmDownloadCapture").count()
    ((idle, note, download), errors, calls), _, memory = _open(fn)
    assert errors == []
    assert "Nothing captured yet" in idle
    total = len(memory.build_stable_text()) + len(memory.build_dynamic_text())     # the stable block and the tail
    assert f"2 system blocks, {total:,} characters, 1 marked for the cache" in note
    assert ("POST", "/api/next-ui/inspector") in calls and download == 1


def test_the_first_card_says_in_plain_words_what_leaves_this_computer():
    remote = dict(MODEL, words={"reach": "remote", "to": "Anthropic", "region": None, "source": None,
                                "line": "sent to Anthropic · region unknown"})
    drone = dict(DRONE, words={"reach": "local", "line": "stays on this machine"})

    def fn(page):
        page.wait_for_function("document.querySelector('#pmWhere .pm-to') && document.querySelector('#pmWhere .pm-to').dataset.reach === 'remote'")
        return page.evaluate("""(() => ({first: document.getElementById('promptManager').firstElementChild.id,
            text: document.getElementById('pmWhere').innerText,
            reach: [...document.querySelectorAll('#pmWhere .pm-to')].map(b => b.dataset.reach)}))()""")
    (f, errors, _), _a, _m = _open(fn, model=remote, drone=drone)
    assert errors == [] and f["first"] == "pmWhere"
    assert "sent to Anthropic · region unknown" in f["text"] and "can read all of it" in f["text"]
    assert "Stays on this computer" in f["text"] and "only what is recalled goes" in f["text"]
    assert "Drone: stays on this machine" in f["text"]
    assert f["reach"] == ["remote", "local"]


def test_a_local_brain_is_told_without_a_company_reading_it():
    local = dict(MODEL, words={"reach": "local", "line": "stays on this machine"})

    def fn(page):
        page.wait_for_function("document.querySelector('#pmWhere .pm-to').dataset.reach === 'local'")
        return page.locator("#pmWhere").inner_text()
    (text, errors, _), _a, _m = _open(fn, model=local, drone=dict(DRONE, selected=None))
    assert errors == []
    assert "Brain: stays on this machine. None of it leaves this computer." in text and "can read" not in text and "Drone:" not in text


def test_a_layer_over_its_budget_is_marked_in_the_list_the_bar_and_the_inspector():
    def fn(page):
        page.click("#pmList .pm-item[data-id='soul']")
        page.wait_for_selector("#pmInspTitle")
        return (page.locator("#pmList .pm-item[data-id='soul']").get_attribute("class"),
                page.locator("#pmBar .pm-seg[data-id='soul']").get_attribute("class"),
                page.locator("#pmList .pm-item[data-id='soul'] .n.ch small").inner_text(),
                page.locator("#pmList .pm-item[data-id='memory'] .n.ch small").inner_text(),
                page.locator("#pmInspector").inner_text())
    ((item, seg, small, mem, insp), errors, _), a, _ = _open(fn, budgets={"soul": 20})
    assert errors == []
    assert "over" in item.split() and "over" in seg.split()
    assert small == "over 20 B budget" and mem == "of 16,384 B budget"
    soul = {r["id"]: r for r in a["layers"]}["soul"]
    assert f"{soul['bytes'] - 20:,} bytes over its budget" in insp
    assert "Budget note" in [r["title"] for r in a["layers"]]


def test_the_daily_logs_show_their_caps_in_the_list_and_the_inspector():
    def fn(page):
        page.click("#pmList .pm-item[data-id='daily_context']")
        page.wait_for_selector("#pmInspTitle")
        return (page.locator("#pmList .pm-item[data-id='daily_context'] .n.ch small").inner_text(),
                page.locator("#pmInspector").inner_text())
    ((small, insp), errors, _), _a, _ = _open(fn)
    assert errors == []
    assert small == "cut at 8,000 chars a day"
    assert "TODAY'S CAP, CHARS" in insp.upper() and "Cut, not told" in insp and '"caps"' in insp


def test_the_tool_definitions_are_shown_as_part_of_the_primary_prompt_and_explained_on_hover():
    def fn(page):
        sets = page.evaluate("[...document.querySelectorAll('.pm-set .pm-num')].map(n => n.textContent)")
        page.locator("#pmList .pm-item[data-id='tools'] .pm-i").hover()
        page.wait_for_selector("#pmTip:not([hidden])")
        tip = page.locator("#pmTip").inner_text()
        page.locator("#pmList .pm-item[data-id='tools']").click()
        page.wait_for_selector("#pmToolMenu .pm-tool")
        return (sets, tip, page.locator("#pmList .pm-item[data-id='tools']").inner_text(),
                page.locator("#pmInspector .pm-eyebrow").inner_text(), page.locator("#pmToolMenu").inner_text())
    ((sets, tip, row, eyebrow, menu), errors, _), a, _ = _open(fn)
    assert errors == []
    assert "part of the primary prompt" in tip and "tools field" in tip
    assert "part of the primary prompt" in row and "ALWAYS" in row
    assert eyebrow.lower().startswith("primary prompt")
    assert "palace_search" in menu and "read_file" in menu
    raw = sum(r["est_tokens"] or 0 for r in a["layers"] if r["side"] == "stable" and r["included"] and not r["switchable"])
    assert sets[0] == f"≈ {raw + a['tools']['est_tokens']:,} tok stable"    # Raw counts the tools too


def test_the_page_stays_still_while_nothing_changes():
    # Timers run twenty times faster, so 1.5 s here is half a minute of the page's polling.
    fast = "const _si=window.setInterval;window.setInterval=(f,ms,...a)=>_si(f,Math.max(1,ms/20),...a);"
    # The page draws once more when its first inspector answer arrives; count from after that.
    fast += ("const _j=Response.prototype.json;Response.prototype.json=function(){return _j.call(this).then(v=>{"
             "if(this.url.endsWith('/api/next-ui/inspector'))setTimeout(()=>{window.__opened=true;});return v;});};")
    def fn(page):
        page.wait_for_function("window.__opened")
        page.evaluate("window.__redraws=0;new MutationObserver(()=>window.__redraws++)"
                      ".observe(document.getElementById('promptManager'),{childList:true})")
        page.wait_for_timeout(1500)
        return page.evaluate("window.__redraws"), page.evaluate(
            "getComputedStyle(document.querySelector('.pm-seg'),'::before').animationName")
    ((redraws, sheen), errors, _), _, _ = _open(fn, init=fast)
    assert errors == []
    assert redraws == 0 and sheen == "none"
