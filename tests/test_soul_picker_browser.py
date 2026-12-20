"""THE SOUL PICKER in the browser (tower/static/signal-soul.js).

The Persona door in the sidebar opens the picker directly. The page is fed
by a real Tower on a synthetic body, so what is chosen on screen is checked
against the SOUL.md that body really holds afterwards."""
from __future__ import annotations

from pathlib import Path

from _fidelity import DRONE, LEVEL, MODEL, history
from _prompt_body import make_tower
from _tower_page import open_page

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ["signal-bar.js", "signal-soul.js"]
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
GROWN = "# SOUL.md\n\nI grew this soul over many conversations.\n"


def _open(fn, viewport=(1360, 950), signed=True):
    root, _, client = make_tower(traced=0)
    (root / "config" / "SOUL.md").write_text(GROWN, encoding="utf-8")
    if signed:
        (root / "config" / "persona_waiver.json").write_text('{"signed": "2026-12-20T12:00"}', encoding="utf-8")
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
            path = "/" + r.request.url.split("/", 3)[3]
            resp = client.post(path, json=r.request.post_data_json)
            r.fulfill(status=resp.status_code, content_type="application/json", body=resp.get_data(as_text=True))
        page.route("**/api/soul/choose", choose)
        page.route("**/api/soul/waiver", choose)
        page.wait_for_selector("#sigLead[data-state]")
        page.evaluate("document.querySelector(\"#mayaSidebar [data-door='persona']\").click()")
        page.wait_for_selector("#soulPicker .sp-card", state="attached")
        return fn(page)
    result = open_page("chat.html", "/", wrapped, ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS},
                       api=api, viewport=viewport, init_script=INIT)
    return result, root, client


def test_the_persona_door_opens_the_gallery_of_stock_souls():
    def fn(page):
        return (page.evaluate("[...document.querySelectorAll('#soulPicker .sp-card')].map(c => c.dataset.id)"),
                page.locator("#soulPicker").inner_text())
    (ids_text, errors, _), _, client = _open(fn)
    ids, text = ids_text
    assert errors == []
    stock = [t["id"] for t in client.get("/api/soul/gallery").get_json()["templates"]]
    assert ids == stock + ["own"]             # the grown soul is shown as "Your own"
    assert "Galadriel" in text
    assert "Pick a persona" in text and "Nothing added" in text   # None comes first, with its line


def test_picking_a_soul_previews_it_then_writes_it_and_keeps_the_old_one():
    def fn(page):
        page.locator("#soulPicker .sp-card[data-id='galadriel']").click()
        hidden = page.locator("#spPreview").is_hidden()
        page.locator("#spView").click()                  # the SOUL.md text opens on request
        preview = page.locator("#spPreview").inner_text()
        page.locator("#spUse").click()
        page.wait_for_selector("#soulPicker .sp-arch")
        assert hidden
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


def test_none_empties_the_soul_and_the_grown_one_shows_as_your_own_card_until_then():
    def fn(page):
        own = page.locator("#soulPicker .sp-card[data-id='own']").count()
        page.locator("#soulPicker .sp-card[data-id='none']").click()
        preview = page.locator("#spSide").inner_text()
        page.locator("#spUse").click()
        page.wait_for_selector("#soulPicker .sp-card[data-id='none'][aria-current=true]")
        return own, preview, page.locator("#spNote").inner_text(), page.locator("#soulPicker .sp-card[data-id='own']").count()
    ((own_before, preview, note, own_after), errors, _), root, _ = _open(fn)
    assert errors == []
    assert own_before == 1 and own_after == 0
    assert "Nothing is added to the prompt" in preview
    assert "+0 tokens" in note
    assert (root / "config" / "SOUL.md").read_text(encoding="utf-8") == ""
    assert list((root / "soul_archive").glob("*.md"))[0].read_text(encoding="utf-8") == GROWN


def test_how_tokens_work_explains_the_cached_prefix_and_every_card_has_its_art():
    def fn(page):
        before = page.locator("#spExplain").is_hidden()
        page.locator("#spHow").click()
        page.wait_for_function("[...document.querySelectorAll('#soulPicker .sp-card img')].every(i => i.complete)")
        broken = page.evaluate("[...document.querySelectorAll('#soulPicker .sp-card img')].filter(i => !i.naturalWidth).length")
        return before, page.locator("#spExplain").inner_text(), broken, page.locator("#soulPicker .sp-card img").count()
    ((before, explain, broken, imgs), errors, _), _, client = _open(fn)
    assert errors == []
    assert before and "cached prefix at marginal cost" in explain and "full price" in explain
    assert imgs == len(client.get("/api/soul/gallery").get_json()["templates"]) + 1 and broken == 0


def test_unticked_the_page_shows_the_waiver_alone_and_the_box_deals_the_hand():
    visible = "[...document.querySelectorAll('#soulPicker .sp-card, #spSide')].filter(e => e.offsetWidth > 0).length"

    def fn(page):
        shown, before = page.locator("#spWaiver").inner_text(), page.evaluate(visible)
        page.locator("#spSign").check()
        page.wait_for_function("!document.getElementById('soulPicker').classList.contains('sp-plain')")
        after, ticked = page.evaluate(visible), page.locator("#spWaiver").inner_text()
        page.locator("#soulPicker .sp-card[data-id='galadriel']").click()
        label = page.locator("#spUse").inner_text()
        page.locator("#spSign").uncheck()
        page.wait_for_function("document.getElementById('soulPicker').classList.contains('sp-plain')")
        return shown, before, after, ticked, label, page.evaluate(visible)
    ((shown, before, after, ticked, label, off), errors, _), root, client = _open(fn, signed=False)
    assert errors == []
    assert "PERSONA WAIVER" in shown.upper() and "Jarvis" in shown and "Brain & Drone" in shown
    assert "character" in shown and "sign" not in shown.lower()
    assert before == 0                          # no cards, no side panel
    assert after > 9                            # the hand and the side panel
    assert ticked.strip() == "I'm in it for the character."    # ticked: the box alone
    assert label == "Use Galadriel"
    assert off == 0                             # unticked: the hand is put away again
    assert client.get("/api/soul/gallery").get_json()["waiver_signed"] is None
    assert (root / "config" / "SOUL.md").read_text(encoding="utf-8") == GROWN   # nothing chosen by the box


def test_an_agreed_waiver_opens_on_the_hand_with_the_box_ticked():
    def fn(page):
        return page.locator("#spSign").is_checked(), page.locator("#soulPicker .sp-card").first.is_visible()
    ((ticked, cards), errors, _), _, _ = _open(fn)
    assert errors == [] and ticked and cards
