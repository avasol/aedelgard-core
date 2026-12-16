"""What lived only on the old home page (tower/templates/index.html, retired in
step 5) has a home in the current interface (Status page work, 2026-11-27):

    import a plain-text export, erase this mind   Vault & Backups (backup.html)
    media settings                                Media (media.html)
    the mind's files, read only                   Identity & Soul (signal-mind.js)
    the heartbeat switch and interval             Steward & Dreamer (signal-rhythms.js)
    the brain strip                               Brain & Drone (tests/test_brain_strip_browser.py)

Every figure and file here is invented."""
from __future__ import annotations

import json
from pathlib import Path

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "tower" / "templates"


def _posts(page, sink):
    """Record every write the page makes: (path, JSON body or None)."""
    def on_request(req):
        if req.method == "GET":
            return
        path = "/" + req.url.split("//", 1)[1].split("/", 1)[1].split("?")[0]
        try:
            body = json.loads(req.post_data or "null")
        except Exception:
            body = None
        sink.append((req.method, path, body))
    page.on("request", on_request)


# ── Vault & Backups: import and erase ────────────────────────────────────────

def test_the_backup_page_carries_import_and_erase_on_the_livery():
    html = (TEMPLATES / "backup.html").read_text(encoding="utf-8")
    for needle in ("/api/mind/import-plain", "/api/mind/import-plain/status", "/api/mind/erase",
                   "a minute per 1,000 memories", "ERASE MY MIND"):
        assert needle in html, needle
    assert html.index('id="eraseSection"') > html.index('id="importSection"') > html.index("/api/mind/export-plain")
    for sec in ('id="importSection"', 'id="eraseSection"'):
        added = html[html.index(sec):html.index("</section>", html.index(sec))]
        assert "#" not in added, "the new sections take every colour from the livery tokens"


def _backup(fn, api=None):
    base = {"/api/backup/preferences": {"cloud_key_present": False, "preference": {"mode": ""}},
            "/api/backup/restore/status": {"pending_restore": False, "rescue_available": False}}
    base.update(api or {})
    return open_page("backup.html", "/backup", fn, api=base)


def test_erase_refuses_anything_but_the_exact_phrase():
    posts = []

    def fn(page):
        _posts(page, posts)
        page.on("dialog", lambda d: d.accept())
        said = []
        for typed in ("", "erase my mind", "ERASE MY MIND!", "ERASE"):
            page.locator("#eraseConfirm").fill(typed)
            page.locator("#eraseBtn").click()
            said.append(page.locator("#eraseOut").inner_text())
        return said
    said, errors, _ = _backup(fn)
    assert errors == []
    assert all("ERASE MY MIND" in s for s in said)
    assert posts == []                                    # nothing was sent


def test_erase_with_the_exact_phrase_asks_once_more_then_sends_it():
    posts, asked = [], []

    def fn(page):
        _posts(page, posts)
        page.locator("#eraseConfirm").fill("ERASE MY MIND")
        page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
        page.locator("#eraseBtn").click()
        declined = list(posts)
        page.once("dialog", lambda d: (asked.append(d.message), d.accept()))
        page.locator("#eraseBtn").click()
        page.wait_for_function("document.getElementById('eraseOut').textContent.includes('Erased')")
        return declined, page.locator("#eraseOut").inner_text()
    (declined, out), errors, _ = _backup(fn, {"/api/mind/erase": {"deleted": 12, "leftovers": [], "note": "Close Aedelgard."}})
    assert errors == []
    assert declined == [] and len(asked) == 2 and "no undo" in asked[0].lower()
    assert posts == [("POST", "/api/mind/erase", {"confirm": "ERASE MY MIND"})]
    assert "12" in out and "Close Aedelgard." in out


def test_import_wants_a_file_first_and_then_follows_the_progress():
    posts = []

    def fn(page):
        _posts(page, posts)
        page.locator("#importBtn").click()
        empty = page.locator("#importOut").inner_text()
        page.locator("#importFile").set_input_files(
            {"name": "mind.zip", "mimeType": "application/zip", "buffer": b"PK invented"})
        page.locator("#importBtn").click()
        page.wait_for_function("document.getElementById('importOut').textContent.includes('Imported')")
        return empty, page.locator("#importOut").inner_text()
    api = {"/api/mind/import-plain": {"ok": True},
           "/api/mind/import-plain/status": {"state": "done", "counts": {"drawers": 6, "facts": 2}}}
    (empty, done), errors, _ = _backup(fn, api)
    assert errors == []
    assert "Choose a .zip file first" in empty
    assert [(m, p) for m, p, _ in posts] == [("POST", "/api/mind/import-plain")]
    assert "6 memories" in done and "2 facts" in done and "Restart Aedelgard" in done


# ── Media: what is kept ──────────────────────────────────────────────────────

def test_the_media_page_reads_and_saves_what_is_kept():
    posts = []

    def fn(page):
        _posts(page, posts)
        page.wait_for_function("document.getElementById('mediaMirror').value !== ''")
        before = (page.locator("#mediaKeepPrompts").is_checked(), page.locator("#mediaMirror").input_value())
        page.locator("#mediaKeepPrompts").uncheck()
        page.locator("#mediaMirror").fill("  D:/copies  ")
        page.locator("#mediaSettingsSave").click()
        page.wait_for_function("document.getElementById('mediaSettingsMsg').textContent !== ''")
        return before, page.locator("#mediaSettingsMsg").inner_text()
    api = {"/api/media": {"items": [], "count": 0, "next_before": None},
           "/api/media/settings": lambda args, method="GET": {"keep_prompts": True, "mirror_dir": "D:/old"}}
    (before, msg), errors, _ = open_page("media.html", "/media", fn, api=api)
    assert errors == []
    assert before == (True, "D:/old")
    assert posts == [("POST", "/api/media/settings", {"keep_prompts": False, "mirror_dir": "D:/copies"})]
    assert msg == "Saved"


# ── the shell: files on the Mind page, the heartbeat under Memory ────────────

FILES = {"config": [{"name": "SOUL.md", "size": 2048, "modified": "2026-11-20 09:00"},
                    {"name": "MEMORY.md", "size": 512, "modified": "2026-11-26 18:30"}],
         "memory": [{"name": "2026-11-27.md", "size": 4096, "modified": "2026-11-27 13:00"}]}
SCHED = {"heartbeat_enabled": True, "heartbeat_interval": 20, "valid_intervals": [5, 10, 20, 30]}


def _shell(fn, scripts, api, steward_dreamer=False):
    base = {
        "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/next-ui/live": {"your_mind": {"cards": []}, "triad": {"skills": []}},
        "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
        "/api/prompt/anatomy": {"layers": []}, "/api/lodge": {"skills": []},
        "/api/scars": {"scars": [], "drafts": [], "max": 12},
    }
    base.update(api)

    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        return fn(page)
    return open_page("chat.html", "/", wrapped, viewport=(1360, 950), api=base,
                     ctx={"body_version": "t", "shell_version": "", "signal_scripts": ["signal-bar.js"] + scripts,
                          "steward_dreamer": steward_dreamer})


def test_the_mind_page_lists_the_minds_files_and_opens_one_read_only():
    posts, asked = [], []

    def file(args):
        asked.append((args.get("area"), args.get("name")))
        return {"name": args.get("name"), "content": "# Soul\n\n<b>plain text, not markup</b>\n"}

    def fn(page):
        _posts(page, posts)
        page.locator("#mayaSidebar [data-door='your_mind']").click()
        page.wait_for_selector("#mind-files .mi-file")
        first = page.locator("#mind-files .mi-file").all_inner_texts()
        page.locator("#mind-files [data-area='memory']").click()
        second = page.locator("#mind-files .mi-file").all_inner_texts()
        page.locator("#mind-files [data-area='config']").click()
        page.locator("#mind-files .mi-file").first.click()
        page.wait_for_selector("#mind-files pre")
        return (first, second, page.locator("#mind-files pre").inner_text(), page.locator("#mind-files").inner_html(),
                page.locator("#mind-files textarea, #mind-files input, #mind-files [contenteditable]").count(),
                page.evaluate("document.documentElement.scrollWidth > innerWidth"))
    (first, second, text, inner, editable, overflow), errors, _ = _shell(
        fn, ["signal-mind.js"], {"/api/mind/files": FILES, "/api/mind/file": file})
    assert errors == []
    assert len(first) == 2 and "SOUL.md" in first[0] and "2.0 kB" in first[0] and "2026-11-20 09:00" in first[0]
    assert len(second) == 1 and "2026-11-27.md" in second[0]
    assert asked == [("config", "SOUL.md")]
    assert "<b>plain text, not markup</b>" in text and "&lt;b&gt;plain text" in inner
    assert editable == 0 and posts == [] and not overflow            # read only: nothing to type in, nothing sent


def test_the_heartbeat_is_switched_and_paced_under_memory():
    """Steward & Dreamer switched off (the default): Memory's Heartbeat door holds the heartbeat alone."""
    posts, state = [], dict(SCHED)

    def sched(args, method="GET"):
        return state

    def beat(args, method="POST"):
        return state

    def fn(page):
        def on_request(req):                       # the stubbed body applies the write before it answers
            if req.method == "POST" and req.url.endswith("/api/scheduler/heartbeat"):
                body = json.loads(req.post_data)
                posts.append(body)
                state.update(heartbeat_enabled=body["enabled"], heartbeat_interval=body["interval"])
        page.on("request", on_request)
        page.locator("#triadTabs [data-pillar='memory']").click()
        page.locator("#mayaSidebar [data-door='rhythms']").click()
        page.wait_for_selector("#rhHeartbeatSwitch")
        before = (page.locator("#rhHeartbeatSwitch").get_attribute("aria-checked"),
                  page.locator("#rhHeartbeatEvery").input_value(),
                  page.evaluate("[...document.querySelectorAll('#rhHeartbeatEvery option')].map(o => o.value)"))
        page.locator("#rhHeartbeatEvery").select_option("30")
        page.wait_for_function("document.getElementById('rhHeartbeatEvery').value === '30' && !document.getElementById('rhHeartbeatEvery').disabled")
        page.locator("#rhHeartbeatSwitch").click()
        page.wait_for_selector("#rhHeartbeatSwitch[aria-checked='false']")
        return (before, page.locator("#rh-heartbeat").inner_text(),
                page.locator("#mayaSidebar [data-door='rhythms']").inner_text(),
                page.locator("#mayaViewRhythms").inner_text())
    rhythms = {"rhythms": [{"key": "steward", "name": "Steward", "enabled": True, "times": "10:00/16:00 CET",
                            "explain": {}, "spend": {}}]}
    (before, text, door, view), errors, _ = _shell(
        fn, ["signal-rhythms.js"],
        {"/api/scheduler/rhythms": rhythms, "/api/scheduler": sched, "/api/scheduler/heartbeat": beat})
    assert errors == []
    assert before == ("true", "20", ["5", "10", "20", "30"])
    assert posts == [{"enabled": True, "interval": 30}, {"enabled": False, "interval": 30}]
    assert "Off" in text
    assert door == "Heartbeat" and "Steward" not in view and "Dreamer" not in view


def test_a_body_without_a_scheduler_shows_no_heartbeat_card():
    def fn(page):
        page.locator("#triadTabs [data-pillar='memory']").click()
        page.wait_for_selector("#rh-steward")
        page.wait_for_timeout(300)
        return page.locator("#rh-heartbeat").count()
    rhythms = {"rhythms": [{"key": "steward", "name": "Steward", "enabled": True, "times": "10:00/16:00 CET",
                            "explain": {}, "spend": {}}]}
    count, errors, _ = _shell(fn, ["signal-rhythms.js"],
                              {"/api/scheduler/rhythms": rhythms, "/api/scheduler": {"error": "Scheduler not available"}},
                              steward_dreamer=True)
    assert errors == [] and count == 0
