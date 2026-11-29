"""TIPS in the browser (tower/static/signal-tips.js, docs/SPEC_tips.md).

The body decides whether there is a tip; the page only shows it. A real chat
page gets a stubbed /api/tips/next and the card's three buttons are pressed.
"""
from __future__ import annotations

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page

SCRIPTS = ["signal-bar.js", "signal-tips.js"]
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;window.AE_TIPS_DELAY_MS=0;")
TIP = {"id": "image-order", "title": "Your keys can make images",
       "text": "Ask your mind for an image and it makes one with your own key.",
       "known_as": "Elsewhere this is the image generation of a chat subscription.",
       "go": {"label": "Open Keys & Repos", "click": "aspKeys"}}


def _open(fn, tip=TIP, viewport=(1360, 950)):
    api = {
        "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
        "/api/tips/next": {"tip": tip},
    }

    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        return fn(page)
    return open_page("chat.html", "/", wrapped, ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS},
                     api=api, viewport=viewport, init_script=INIT)


def test_a_tip_is_shown_once_and_got_it_puts_it_away():
    def fn(page):
        page.wait_for_selector("#aeTip")
        text = page.locator("#aeTip").inner_text()
        buttons = page.locator("#aeTip button").all_inner_texts()
        cards = page.locator("#aeTip").count()
        page.locator("#aeTip .tip-got").click()
        page.wait_for_function("!document.getElementById('aeTip')")
        page.wait_for_timeout(100)
        return text, buttons, cards
    (text, buttons, cards), errors, calls = _open(fn)
    assert errors == []
    assert cards == 1
    assert "WORTH KNOWING" in text.upper() and TIP["title"] in text and TIP["text"] in text and TIP["known_as"] in text
    assert buttons == ["Open Keys & Repos", "Got it", "Another", "Pause tips"]
    assert ("POST", "/api/tips/image-order/seen") in calls
    assert calls.count(("GET", "/api/tips/next")) == 1


def test_show_me_opens_the_place_and_counts_as_seen():
    def fn(page):
        page.wait_for_selector("#aeTip")
        # the test page has no Keys panel script, so stand in for the menu item's own handler
        page.evaluate("var k = document.getElementById('aspKeys'); k.onclick = null;"
                      " k.addEventListener('click', function(){ window.__opened = true; })")
        page.locator("#aeTip .tip-go").click()
        page.wait_for_function("window.__opened === true")
        return page.locator("#aeTip").count()
    left, errors, calls = _open(fn)
    assert errors == [] and left == 0
    assert ("POST", "/api/tips/image-order/seen") in calls


def test_a_command_tip_puts_the_command_in_the_message_box_without_sending_it():
    tip = {"id": "drone", "title": "Hand work to a worker drone", "text": "Type /drone to choose.",
           "command": "drone", "go": {"label": "Try /drone", "type": "/drone"}}

    def fn(page):
        page.wait_for_selector("#aeTip")
        page.locator("#aeTip .tip-go").click()
        page.wait_for_function("document.getElementById('input').value.indexOf('/drone') === 0")
        page.wait_for_timeout(150)
        return (page.evaluate("document.getElementById('input').value"),
                page.evaluate("document.activeElement && document.activeElement.id"),
                page.locator("#aeTip").count())
    (value, focused, left), errors, calls = _open(fn, tip=tip)
    assert errors == []
    assert value == "/drone " and focused == "input" and left == 0
    assert ("POST", "/api/tips/drone/seen") in calls
    assert not any(m == "POST" and p in ("/api/chat", "/api/command", "/api/commands/run") for m, p in calls)


def test_another_marks_the_tip_seen_and_asks_for_the_next_one_now():
    def fn(page):
        page.wait_for_selector("#aeTip")
        page.locator("#aeTip .tip-more").click()
        page.wait_for_timeout(300)
        return True
    _, errors, calls = _open(fn)
    assert errors == []
    seen, more = calls.index(("POST", "/api/tips/image-order/seen")), None
    gets = [i for i, c in enumerate(calls) if c == ("GET", "/api/tips/next")]
    assert len(gets) == 2 and gets[1] > seen           # asked again, after the tip was marked seen


def test_pause_asks_the_body_for_a_month_of_quiet():
    def fn(page):
        page.wait_for_selector("#aeTip")
        page.locator("#aeTip .tip-pause").click()
        page.wait_for_function("!document.getElementById('aeTip')")
        page.wait_for_timeout(100)
        return True
    _, errors, calls = _open(fn)
    assert errors == []
    assert ("POST", "/api/tips/pause") in calls
    assert not any(p.endswith("/seen") for _, p in calls)


def test_no_tip_means_no_card_and_a_tip_without_a_place_has_no_show_me_button():
    def none(page):
        page.wait_for_timeout(300)
        return page.locator("#aeTip").count()
    count, errors, _ = _open(none, tip=None)
    assert errors == [] and count == 0

    def plain(page):
        page.wait_for_selector("#aeTip")
        return page.locator("#aeTip button").all_inner_texts()
    buttons, errors, _ = _open(plain, tip={"id": "coms", "title": "T", "text": "Type /coms."})
    assert errors == [] and buttons == ["Got it", "Another", "Pause tips"]


def test_a_tip_can_only_open_a_menu_item_or_a_page_on_this_body():
    def fn(page):
        page.wait_for_selector("#aeTip")
        page.locator("#aeTip .tip-go").click()
        page.wait_for_timeout(200)
        return page.url
    url, errors, _ = _open(fn, tip={"id": "x", "title": "T", "text": "t.",
                                    "go": {"label": "Go", "href": "//evil.example.com/"}})
    assert errors == [] and url == "http://body.test/"


def test_the_tip_fits_a_phone_and_leaves_the_message_box_usable():
    def fn(page):
        page.wait_for_selector("#aeTip")
        return page.evaluate("""() => {
            const r = document.getElementById('aeTip').getBoundingClientRect();
            const c = document.querySelector('.composer').getBoundingClientRect();
            return {left: r.left, right: r.right, top: r.top, bottom: r.bottom,
                    w: window.innerWidth, h: window.innerHeight, composer_top: c.top};
        }""")
    for viewport in ((390, 844), (1360, 950)):
        box, errors, _ = _open(fn, viewport=viewport)
        assert errors == []
        assert box["left"] >= 0 and box["right"] <= box["w"] and box["top"] >= 0, viewport
        assert box["bottom"] <= box["composer_top"], f"the tip covers the message box at {viewport}"
