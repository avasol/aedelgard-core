"""THE STATUS PAGE, in the shell (tower/static/signal-status.js).

The cog opens a Status door: how long the Body has been awake, its version,
readiness, what waits on the person, the prompt cache over the newest ledger
calls, what is happening now, and memory and vault. The ledger rows here are
invented, shaped by the real harness.cost_ledger.recent(); every other figure is
a stub."""
from __future__ import annotations

import json
import re
from pathlib import Path

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page
from harness import cost_ledger

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tower" / "static" / "signal-status.js"
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
STARTED = 1795000000.0

PULSE = {
    "activity": {"brain_busy": False, "drone_running": 1, "drone_waiting": 0,
                 "heartbeat": {"enabled": True, "interval": 30, "started_at": None, "topic": None},
                 "pending_wake": False},
    "readiness": {"ready": True, "summary": "ready",
                  "checks": [{"name": "memory", "ok": True, "detail": ""}, {"name": "disk", "ok": True, "detail": ""}]},
    "shadow": {"aedk_present": True, "continuous": True, "last_push_at": STARTED, "last_result": "ok", "dirty": False},
    "palace": {"drawers": 18402, "palace_mb": 412.0, "queue_pending": 0, "queue_warn": False},
}


def _rows(tmp_path, n=50):
    """n invented calls through the real ledger reader: of every ten, one cold
    start, one small steward call with no cache, eight that read from cache."""
    mem = tmp_path / "memory"
    mem.mkdir()
    lines = []
    for i in range(n):
        row = {"ts": "2026-11-27T%02d:%02d:00+00:00" % (10 + i // 60, i % 60), "model": "example-brain",
               "provider": "example", "input": 1000, "cache_read": 9000, "cache_write": 0, "output": 200,
               "channel": "tower", "cold": False}
        if i % 10 == 3:
            row.update(cache_read=0, cache_write=5000, cold=True)
        elif i % 10 == 7:
            row.update(input=300, cache_read=0, channel="<b>steward</b>", model="example-small")
        lines.append(json.dumps(row))
    (mem / "cost_ledger.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cost_ledger.recent(mem, n)


def _open(fn, calls=(), pulse=PULSE, viewport=(1280, 900), updates=(), problems=()):
    api = {
        "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [{"id": "a1"}]},
        "/api/cascade/summary": {"counts": {}},
        "/api/next-ui/live": {"your_mind": {"cards": []}, "triad": {"skills": []}},
        "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
        "/api/vitals": {"started_at": STARTED, "uptime_s": 273120, "mind": "9.4.2-mind", "shell": "0.9.1",
                        "install": "source", "threads": 9, "messages": 204, "restarts_7d": 2},
        "/api/usage/recent": {"calls": list(calls)},
        "/api/usage": {"cache": {"label": "explicit · 1h"},
                       "lifetime": {"rates": {"rpd_today": 214, "peak_rpm_today": 9}}},
        "/api/pulse": pulse,
        "/api/whatsnew/log": {"updates": list(updates)},
        "/api/status/problems": {"problems": list(problems)},
    }

    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        return fn(page)
    return open_page("chat.html", "/", wrapped,
                     ctx={"body_version": "t", "shell_version": "", "signal_scripts": ["signal-bar.js", "signal-status.js"]},
                     api=api, viewport=viewport, init_script=INIT)


def _status_door(page):
    page.evaluate("document.querySelector(\"#mayaSidebar [data-door='status']\").click()")   # on a phone the rail is a drawer
    page.wait_for_selector("#aeStatus[data-read]")


def _text(page, key):
    return page.locator("#aeStatus [data-st='%s']" % key).inner_text()


# ── the file itself ──────────────────────────────────────────────────────────

def test_the_script_stays_offline_and_wears_only_the_livery_tokens():
    src = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"https?://|//cdn|@import", src)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", src)                 # no colour of its own
    assert not re.search(r"rgba?\(\s*\d", src)                        # rgba() only over a token
    assert "innerHTML" not in src                                      # what the body reports is text, never markup


def test_the_door_sits_with_settings_above_settings_and_help():
    html = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    doors = re.findall(r'data-door="(\w+)" data-pillar="settings"', html)
    assert doors == ["status", "settings_help"]


# ── the page, in real Chromium ───────────────────────────────────────────────

def test_the_cog_opens_status_in_the_shell_beside_settings(tmp_path):
    def fn(page):
        page.locator("#aeGear").click()
        page.locator("#aeOpenStatus").click()
        page.wait_for_selector("#aeStatus[data-read]")
        return (page.locator("#mayaWorkspaceCanvas iframe").count(),
                page.evaluate("[...document.querySelectorAll('#mayaSidebar button[data-door]')]"
                              ".filter(b => !b.hidden).map(b => b.dataset.door)"),
                page.evaluate("document.querySelector(\"#mayaSidebar [data-door='status']\").classList.contains('active')"),
                page.evaluate("getComputedStyle(document.body).backgroundColor"))
    (frames, shown, active, ground), errors, _ = _open(fn, _rows(tmp_path))
    assert errors == []
    assert frames == 0                                    # drawn natively, not a page in a frame
    assert shown == ["status", "settings_help"] and active
    assert ground == "rgb(10, 9, 8)"


def test_the_version_label_in_the_sidebar_opens_status(tmp_path):
    def fn(page):
        page.evaluate("document.querySelector('#mayaSidebar .ae-ver').click()")
        page.wait_for_selector("#aeStatus[data-read]")
        return True
    (opened, errors, _) = _open(fn, _rows(tmp_path))
    assert errors == [] and opened


def test_the_vitals_row_says_awake_version_readiness_and_what_waits(tmp_path):
    def fn(page):
        _status_door(page)
        return [_text(page, k) for k in ("awake", "version", "versionSub", "ready", "waiting")]
    (awake, version, sub, ready, waiting), errors, _ = _open(fn, _rows(tmp_path))
    assert errors == []
    assert awake == "3d 3h 52m"                           # the Body's own uptime, not this browser's clock
    assert version == "9.4.2-mind" and "shell 0.9.1" in sub and "source" in sub
    assert ready == "Ready" and waiting == "1"


def test_fifty_calls_draw_fifty_bars_and_figures_that_match_the_rows(tmp_path):
    rows = _rows(tmp_path)

    def fn(page):
        _status_door(page)
        return (page.evaluate("[...document.querySelectorAll('#aeStatus .st-bar')].map(b => b.dataset.kind)"),
                [_text(page, k) for k in ("hitCalls", "hitTokens", "cold", "maxPrompt", "mode")],
                page.locator("#aeStatus .st-rows tbody tr").count(),
                page.locator("#aeStatus").inner_html())
    (kinds, figures, table_rows, inner), errors, _ = _open(fn, rows)
    assert errors == []
    assert len(kinds) == 50
    assert kinds.count("cold") == 5 and kinds.count("none") == 5 and kinds.count("hit") == 40
    assert kinds[-3] == "none" and kinds[-7] == "cold"    # oldest on the left, newest on the right
    hits = sum(1 for r in rows if r["cache_read"] > 0)
    prompt = sum(r["input"] + r["cache_read"] + r["cache_write"] for r in rows)
    share = round(100 * sum(r["cache_read"] for r in rows) / prompt)
    assert figures == ["%d%%" % round(100 * hits / 50), "%d%%" % share, "5", "10.0k", "explicit · 1h"]
    assert table_rows == 50
    assert "&lt;b&gt;steward&lt;/b&gt;" in inner and "<b>steward</b>" not in inner


def test_the_channel_filter_narrows_the_chart_and_the_figures(tmp_path):
    def fn(page):
        _status_door(page)
        page.locator("#stChannel").select_option("tower")
        return page.locator("#aeStatus .st-bar").count(), _text(page, "hitCalls"), _text(page, "cold")
    (bars, hit, cold), errors, _ = _open(fn, _rows(tmp_path))
    assert errors == []
    assert (bars, hit, cold) == (45, "89%", "5")          # 40 of 45 read from cache


def test_an_empty_ledger_shows_a_sentence_and_no_chart():
    def fn(page):
        _status_door(page)
        return page.locator("#aeStatus .st-bar").count(), page.locator("#aeStatus .st-rows").count(), _text(page, "empty")
    (bars, tables, said), errors, _ = _open(fn)
    assert errors == []
    assert bars == 0 and tables == 0 and "No calls" in said


def test_a_pulse_repaints_now_and_memory_without_asking_again(tmp_path):
    def fn(page):
        _status_door(page)
        before = (_text(page, "brain"), _text(page, "drone"), _text(page, "heartbeat"), _text(page, "calls"),
                  _text(page, "palace"), _text(page, "queue"), _text(page, "vault"), _text(page, "threads"))
        page.evaluate("""window.dispatchEvent(new CustomEvent('ae:pulse', {detail: {
            activity: {brain_busy: true, drone_running: 0, drone_waiting: 2, heartbeat: {enabled: false, interval: 30}},
            readiness: {ready: false, checks: [{name: 'disk', ok: false, detail: 'disk is nearly full'}]},
            shadow: {aedk_present: true, continuous: true, last_push_at: 1, dirty: true},
            palace: {drawers: 18403, palace_mb: 412.0, queue_pending: 1200, queue_warn: true}}}))""")
        after = (_text(page, "brain"), _text(page, "drone"), _text(page, "heartbeat"), _text(page, "ready"),
                 _text(page, "readySub"), _text(page, "queue"), _text(page, "vault"))
        return before, after
    (before, after), errors, calls = _open(fn, _rows(tmp_path))
    assert errors == []
    assert before == ("Idle", "1 running · 0 waiting", "every 30 min", "214 · peak 9 a minute",
                      "18,402 drawers · 412 MB", "0 pending", before[6], "9 · 204 messages")
    assert "up to date" in before[6]
    assert after[:4] == ("Working", "0 running · 2 waiting", "Off", "Not ready")
    assert "disk is nearly full" in after[4] and after[5] == "1,200 pending" and "not yet backed up" in after[6]
    asked = sorted(c[1] for c in calls if c[1] in ("/api/usage/recent", "/api/vitals", "/api/pulse"))
    assert asked == ["/api/pulse", "/api/usage/recent", "/api/vitals"]      # each read once, never again


def test_a_body_with_its_own_key_and_no_pulse_says_so_plainly(tmp_path):
    def fn(page):
        _status_door(page)
        return _text(page, "vault"), _text(page, "brain"), _text(page, "palace")
    pulse = {"shadow": {"aedk_present": False, "continuous": False, "last_push_at": 0, "dirty": True}}
    (vault, brain, palace), errors, _ = _open(fn, _rows(tmp_path), pulse=pulse)
    assert errors == []
    assert "No cloud vault" in vault and brain == "Not reported" and palace == "Not reported"


def test_status_fits_a_phone(tmp_path):
    def fn(page):
        _status_door(page)
        return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    (fits, errors, _) = _open(fn, _rows(tmp_path), viewport=(390, 844))
    assert errors == [] and fits


# ── the update log (step 3) ──────────────────────────────────────────────────

UPDATES = [
    {"version": "9.4.2", "applied_at": "2026-11-24T10:20:00", "name": "Example <i>release</i>",
     "lines": ["First line of the notes.", "Second line of the notes."]},
    {"version": "9.4.1", "applied_at": "2026-11-21T08:02:00", "name": "Earlier example release", "lines": ["Only line."]},
    {"version": "9.3.9", "applied_at": "2026-11-17T07:15:00", "name": "", "lines": []},
]


def test_the_updates_card_lists_each_applied_update_and_opens_to_its_notes(tmp_path):
    def fn(page):
        _status_door(page)
        rows = page.locator("#aeStatus .st-update")
        first = (rows.nth(0).evaluate("e => e.open"), rows.nth(0).locator("li").all_inner_texts())
        closed = rows.nth(1).evaluate("e => e.open")
        rows.nth(1).locator("summary").click()
        return (rows.count(), first, closed, rows.nth(1).locator("li").all_inner_texts(),
                rows.nth(0).locator("summary").inner_text(), rows.nth(2).inner_text(),
                page.locator("#aeStatus").inner_html())
    (count, first, closed, second, summary, bare, inner), errors, _ = _open(fn, _rows(tmp_path), updates=UPDATES)
    assert errors == []
    assert count == 3
    assert first == (True, ["First line of the notes.", "Second line of the notes."])     # the newest is open
    assert closed is False and second == ["Only line."]
    assert "9.4.2" in summary and "24 Nov" in summary
    assert "9.3.9" in bare and "Notes did not ship with this version" in bare
    assert "&lt;i&gt;release&lt;/i&gt;" in inner and "<i>release</i>" not in inner


def test_no_updates_yet_says_when_the_list_starts():
    def fn(page):
        _status_door(page)
        return page.locator("#aeStatus .st-update").count(), _text(page, "noUpdates")
    (count, said), errors, _ = _open(fn)
    assert errors == []
    assert count == 0 and "No updates recorded yet" in said


# ── the deep link (step 5): the Tower's own address lands here ───────────────

def _open_at(fragment, fn):
    api = {"/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
           "/api/thinking/level": LEVEL, "/api/approvals": {"pending": []}, "/api/pulse": PULSE,
           "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}}}

    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        return fn(page)
    return open_page("chat.html", "/", wrapped, api=api, viewport=(1280, 900), init_script=INIT, fragment=fragment,
                     ctx={"body_version": "t", "shell_version": "", "signal_scripts": ["signal-bar.js", "signal-status.js"]})


def test_the_status_link_opens_the_shell_with_the_status_door_showing():
    def fn(page):
        page.wait_for_selector("#aeStatus[data-read]")
        return (page.evaluate("document.querySelector(\"#mayaSidebar [data-door='status']\").classList.contains('active')"),
                page.evaluate("document.getElementById('mayaWorkspaceCanvas').hidden"))
    (active, hidden), errors, _ = _open_at("#status", fn)
    assert errors == [] and active and hidden is False


def test_without_the_link_the_shell_opens_on_the_conversation():
    def fn(page):
        page.wait_for_timeout(300)
        return page.locator("#aeStatus").count(), page.evaluate("document.getElementById('mayaWorkspaceCanvas').hidden")
    (count, hidden), errors, _ = _open_at("", fn)
    assert errors == [] and count == 0 and hidden is True


def test_the_status_page_links_the_delta_view():
    def fn(page):
        _status_door(page)
        page.locator("#aeStatus [data-st-open='/delta']").click()
        page.wait_for_selector("#mayaViewPage iframe")
        return page.locator("#mayaViewPage iframe").get_attribute("src")
    (src, errors, _) = _open(fn)
    assert errors == [] and src == "/delta?embed=1"


# ── restarts and recent problems (step 6) ────────────────────────────────────

PROBLEMS = [
    {"when": "2026-11-27 13:05:00", "level": "CRITICAL", "text": "example.tower: disk is full"},
    {"when": "2026-11-27 13:02:17", "level": "ERROR", "text": "example.agent: <b>provider</b> refused"},
    {"when": "2026-11-27 09:44:01", "level": "WARNING", "text": "example.palace: the write queue is long"},
]


def test_the_awake_vital_says_how_often_the_body_restarted(tmp_path):
    def fn(page):
        _status_door(page)
        return _text(page, "awakeSub")
    (sub, errors, _) = _open(fn, _rows(tmp_path))
    assert errors == [] and "2 restarts in the last 7 days" in sub


def test_recent_problems_lists_warnings_and_errors_as_text(tmp_path):
    def fn(page):
        _status_door(page)
        rows = page.locator("#aeStatus .st-problem")
        return (rows.all_inner_texts(),
                page.evaluate("[...document.querySelectorAll('#aeStatus .st-problem')].map(e => e.dataset.level)"),
                page.locator("#aeStatus").inner_html(),
                page.evaluate("document.documentElement.scrollWidth > innerWidth"))
    (texts, levels, inner, overflow), errors, _ = _open(fn, _rows(tmp_path), problems=PROBLEMS)
    assert errors == []
    assert levels == ["CRITICAL", "ERROR", "WARNING"]
    assert "13:05:00" in texts[0] and "disk is full" in texts[0]
    assert "&lt;b&gt;provider&lt;/b&gt;" in inner and "<b>provider</b>" not in inner
    assert not overflow


def test_no_problems_is_one_quiet_sentence():
    def fn(page):
        _status_door(page)
        return page.locator("#aeStatus .st-problem").count(), _text(page, "noProblems")
    (count, said), errors, _ = _open(fn)
    assert errors == []
    assert count == 0 and said == "No warnings or errors in the current log."
