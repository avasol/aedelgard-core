"""THE SOUL PICKER in the browser (tower/static/signal-soul.js).

Identity & Soul -> the Identity & voice card opens the picker. The page is fed
by a real Tower on a synthetic body, so what is chosen on screen is checked
against the SOUL.md that body really holds afterwards."""
from __future__ import annotations

from pathlib import Path

from _fidelity import DRONE, LEVEL, MODEL, history
from _prompt_body import make_tower
from _tower_page import open_page

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ["signal-bar.js", "signal-mind.js", "signal-soul.js"]
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
GROWN = "# SOUL.md\n\nI grew this soul over many conversations.\n"


def _open(fn, viewport=(1360, 950)):
    root, _, client = make_tower(traced=0)
    (root / "config" / "SOUL.md").write_text(GROWN, encoding="utf-8")
    api = {
        "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
        "/api/next-ui/live": lambda args: client.get("/api/next-ui/live").get_json(),
        "/api/soul/gallery": lambda args: client.get("/api/soul/gallery").get_json(),
    }

    def wrapped(page):
        def choose(r):
            resp = client.post("/api/soul/choose", json=r.request.post_data_json)
            r.fulfill(status=resp.status_code, content_type="application/json", body=resp.get_data(as_text=True))
        page.route("**/api/soul/choose", choose)
        page.wait_for_selector("#sigLead[data-state]")
        page.evaluate("document.querySelector(\"#mayaSidebar [data-door='your_mind']\").click()")
        page.locator("#mayaWorkspaceCanvas [data-open-view='viewSoul']").click()
        page.wait_for_selector("#soulPicker .sp-card")
        return fn(page)
    result = open_page("chat.html", "/", wrapped, ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS},
                       api=api, viewport=viewport, init_script=INIT)
    return result, root, client


def test_the_identity_card_opens_the_gallery_of_stock_souls():
    def fn(page):
        return (page.evaluate("[...document.querySelectorAll('#soulPicker .sp-card')].map(c => c.dataset.id)"),
                page.locator("#soulPicker").inner_text())
    (ids_text, errors, _), _, client = _open(fn)
    ids, text = ids_text
    assert errors == []
    stock = [t["id"] for t in client.get("/api/soul/gallery").get_json()["templates"]]
    assert ids == stock
    assert "Galadriel" in text
    assert "Prompt Studio" in text           # where to go for no personality at all


def test_picking_a_soul_previews_it_then_writes_it_and_keeps_the_old_one():
    def fn(page):
        page.locator("#soulPicker .sp-card[data-id='galadriel']").click()
        preview = page.locator("#spPreview").inner_text()
        page.locator("#spUse").click()
        page.wait_for_selector("#soulPicker .sp-arch")
        return preview, page.locator("#spNote").inner_text(), page.locator("#soulPicker").inner_text()
    ((preview, note, text), errors, _), root, _ = _open(fn)
    assert errors == []
    gal = (ROOT / "config" / "soul_templates" / "galadriel.md").read_text(encoding="utf-8")
    assert "Cyber-Elf" in preview
    assert (root / "config" / "SOUL.md").read_text(encoding="utf-8") == gal
    archived = list((root / "soul_archive").glob("*.md"))
    assert len(archived) == 1 and archived[0].read_text(encoding="utf-8") == GROWN
    assert "Galadriel" in note and "saved" in note.lower()
    assert "Saved" in text                   # the archive is listed on the page


def test_a_saved_soul_can_be_restored_from_the_page():
    def fn(page):
        page.locator("#soulPicker .sp-card[data-id='galadriel']").click()
        page.locator("#spUse").click()
        page.wait_for_selector("#soulPicker .sp-arch")
        page.locator("#soulPicker .sp-arch").first.click()
        page.locator("#spUse").click()
        page.wait_for_function("document.getElementById('spNote').textContent.indexOf('restored') >= 0")
        return page.locator("#soulPicker .sp-card[aria-current=true]").count()
    (current_cards, errors, _), root, _ = _open(fn)
    assert errors == []
    assert (root / "config" / "SOUL.md").read_text(encoding="utf-8") == GROWN
    assert current_cards == 0                # the grown soul is not a stock one


def test_the_picker_fits_a_phone():
    def fn(page):
        return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    (fits, errors, _), _, _ = _open(fn, viewport=(390, 844))
    assert errors == [] and fits
