"""Mind -> Mission as a notes desk (tower/static/signal-notarize.js), in real
Chromium against the real notarize routes: the how-to names the trigger words,
notes lead the page, the list sorts, groups and filters by who wrote each note,
superseded notes hide until asked for, and uploading Markdown notarizes it."""
from __future__ import annotations

import json

from _fidelity import DRONE, LEVEL, MODEL, history
from _prompt_body import make_tower
from _tower_page import open_page

INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
SCRIPTS = ["signal-bar.js", "signal-notarize.js"]


def _backdate(root, doc_id, stamp):
    """Move a note's notarized_at (frontmatter only; the seal covers the body)."""
    path = root / "notarized" / (doc_id + ".md")
    text = path.read_text(encoding="utf-8")
    old = next(line for line in text.splitlines() if line.startswith("notarized_at:"))
    path.write_text(text.replace(old, f'notarized_at: "{stamp}"', 1), encoding="utf-8")


def _seed(root, client):
    client.post("/api/notarize", json={"title": "Old Plan", "heading": "launch", "kind": "brief", "body": "v1", "by": "operator"})
    client.post("/api/notarize", json={"title": "Old Plan", "heading": "launch", "kind": "brief", "body": "v2", "by": "operator"})
    client.post("/api/notarize", json={"title": "Script Note", "heading": "ops", "body": "from a script"})
    _backdate(root, "launch/old-plan", "2026-11-02T10:00:00+00:00")
    _backdate(root, "launch/old-plan-v2", "2026-11-20T10:00:00+00:00")


def _open(fn):
    root, _, client = make_tower(traced=0)
    _seed(root, client)

    def upload_route(route):
        req = route.request
        resp = client.post("/api/notarize/upload", data=req.post_data_buffer,
                           content_type=req.headers["content-type"])
        route.fulfill(content_type="application/json", body=json.dumps(resp.get_json()))

    api = {
        "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/activity": {"brain_busy": False, "next_action": {"state": "waiting_user", "owner": "user"}},
        "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
        "/api/next-ui/live": lambda args: client.get("/api/next-ui/live").get_json(),
        "/api/notarize/vault": lambda args: client.get(f"/api/notarize/vault?heading={args.get('heading', 'all')}").get_json(),
        "/api/notarize/doc": lambda args: client.get(f"/api/notarize/doc?id={args.get('id', '')}").get_json(),
    }

    def wrapped(page):
        page.route("**/api/notarize/upload", upload_route)
        page.wait_for_selector("#sigLead[data-state]")
        page.evaluate("document.querySelector(\"#triadTabs [data-pillar='mind']\").click();"
                      "document.querySelector(\"#mayaSidebar [data-door='mission']\").click()")
        page.wait_for_selector("#nvDocList [data-doc-id]")
        return fn(page)

    return open_page("chat.html", "/", wrapped, api=api, viewport=(1360, 950), init_script=INIT,
                     ctx={"body_version": "1.28.97-mind", "shell_version": "0.28.3", "signal_scripts": SCRIPTS})


def _ids(page):
    return page.evaluate("[...document.querySelectorAll('#nvDocList [data-doc-id]')].map(n => n.getAttribute('data-doc-id'))")


def test_notes_lead_the_mission_page_and_the_how_to_names_the_trigger_words():
    def fn(page):
        order = page.evaluate(
            "() => { const w = document.getElementById('mayaViewMission');"
            " return [...w.children].map(c => c.id); }")
        how = page.locator("#nvHowTo summary").inner_text()
        page.wait_for_function("document.getElementById('nvReader').textContent.indexOf('Script Note') !== -1")
        return order, how, _ids(page), page.locator("#nvReader").inner_text()

    (order, how, ids, reader), errors, _ = _open(fn)
    assert errors == []
    assert order[:2] == ["notarizeVault", "missionContract"]
    assert "notarize" in how.lower()
    # newest first, superseded hidden by default, the newest note opens itself
    assert ids == ["ops/script-note", "launch/old-plan-v2"]
    assert "Written by API" in reader


def test_sort_group_and_provenance_filter_and_superseded_toggle():
    def fn(page):
        out = {}
        page.locator("#nvShowSuperseded").check()
        out["all"] = _ids(page)
        page.select_option("#nvSort", "oldest")
        out["oldest"] = _ids(page)
        page.select_option("#nvBy", "You")
        out["you"] = _ids(page)
        page.select_option("#nvBy", "")
        page.select_option("#nvGroup", "by")
        out["groups"] = page.evaluate("[...document.querySelectorAll('#nvDocList .nv-group span:first-child')].map(n => n.textContent)")
        page.fill("#nvSearch", "script")
        out["search"] = _ids(page)
        return out

    out, errors, _ = _open(fn)
    assert errors == []
    assert set(out["all"]) == {"ops/script-note", "launch/old-plan-v2", "launch/old-plan"}
    assert out["oldest"][0] == "launch/old-plan"
    assert set(out["you"]) == {"launch/old-plan", "launch/old-plan-v2"}
    assert out["groups"] == ["You", "API"]
    assert out["search"] == ["ops/script-note"]


def test_uploading_markdown_notarizes_each_file_and_opens_it():
    def fn(page):
        page.locator("#nvHeadings [data-heading='launch']").click()
        page.wait_for_function("document.querySelectorAll('#nvDocList [data-doc-id]').length === 1")
        page.set_input_files("#nvUploadInput", files=[
            {"name": "Field Notes.md", "mimeType": "text/markdown", "buffer": b"# Field notes\nSee [[Old Plan]]."},
            {"name": "photo.png", "mimeType": "image/png", "buffer": b"x"},
        ])
        page.wait_for_function("document.getElementById('nvStatusNote').textContent.indexOf('Sealed 1 note') !== -1")
        page.wait_for_function("document.getElementById('nvReader').textContent.indexOf('Field Notes') !== -1")
        return page.locator("#nvStatusNote").inner_text(), _ids(page), page.locator("#nvReader").inner_text()

    (status, ids, reader), errors, _ = _open(fn)
    assert errors == []
    assert "into launch" in status
    assert "launch/field-notes" in ids
    assert "Written by Upload" in reader and "File Field Notes.md" in reader


def test_a_note_has_its_own_address_that_opens_mission_on_it():
    _, _, client = make_tower(traced=0)
    client.post("/api/notarize", json={"title": "Deep Note", "heading": "ops", "body": "x"})
    r = client.get("/mission/ops/deep-note")
    assert r.status_code == 302 and r.headers["Location"].endswith("/chat#mission/ops/deep-note")

    def fn(page):
        page.evaluate("location.hash = '#mission/launch/old-plan-v2'")
        page.wait_for_function("document.getElementById('nvReader') && document.getElementById('nvReader').textContent.indexOf('Old Plan') !== -1")
        page.locator("#nvDocList [data-doc-id='ops/script-note']").click()
        page.wait_for_function("location.hash === '#mission/ops/script-note'")
        page.locator("#mayaSidebar [data-door='workspace']").click()
        return page.evaluate("location.hash")

    hash_after_leaving, errors, _ = _open(fn)
    assert errors == []
    assert hash_after_leaving == ""


def test_open_takes_a_vault_path_and_opens_the_mission_door():
    def fn(page):
        page.locator("#mayaSidebar [data-door='workspace']").click()
        page.evaluate("window.AeNotarize.open('notarized/launch/old-plan-v2.md')")
        page.wait_for_function("document.getElementById('nvReader') && document.getElementById('nvReader').textContent.indexOf('Old Plan') !== -1")
        return page.evaluate("[location.hash, window.AeNotarize.href('launch/old-plan-v2')]")

    (hash_, href), errors, _ = _open(fn)
    assert errors == []
    assert hash_ == "#mission/launch/old-plan-v2" and href == "/mission/launch/old-plan-v2"
