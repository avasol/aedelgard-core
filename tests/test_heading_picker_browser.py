"""PROTECTED — job heading-picker-1 (docs/SPEC_signal_convoy.md §5).

The heading picker becomes a chip with its own menu, like its neighbours, and
loses the emoji. The <select id="compassDial"> stays in the page as the single
source of truth: everything that reads or drives it keeps working."""
from __future__ import annotations

import re

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page

SCRIPT = "signal-heading.js"
SCRIPTS = ["signal-bar.js", SCRIPT]

INIT = ("window.streams=[];window.EventSource=class{constructor(u){this.url=u;this.readyState=1;"
        "streams.push(this);}close(){this.readyState=2;}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
COMPASS = {"current": {"name": "lighthouse", "slug": "lighthouse"}, "scars": [], "scars_cap": 12,
           "history": [{"name": "lighthouse", "slug": "lighthouse"}, {"name": "orchard", "slug": "orchard"},
                       {"name": "old road", "slug": "old-road", "closed_at": "2026-01-01T00:00:00"}]}
API = {
    "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
    "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
    "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
    "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
    "/api/cascade/summary": {"counts": {}}, "/api/compass": COMPASS,
    "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
}
EMOJI = re.compile("[\U0001F9ED○]")              # the compass and the hollow circle


def _open(fn, viewport=(1280, 900)):
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / "tower/static" / SCRIPT
    assert script.is_file(), f"tower/static/{SCRIPT} does not exist yet"

    def wrapped(page):
        page.wait_for_function("document.getElementById('headingName') && "
                               "document.getElementById('headingName').textContent.trim() === 'lighthouse'")
        return fn(page)
    return open_page("chat.html", "/", wrapped, ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS},
                     api=API, viewport=viewport, init_script=INIT)


def test_the_chip_names_the_heading_and_the_select_steps_out_of_sight():
    def fn(page):
        return page.evaluate("""(() => { const c = document.getElementById('headingChip'), d = document.getElementById('compassDial'),
            r = c.getBoundingClientRect(), lead = document.getElementById('sigLead').getBoundingClientRect();
            return {tag: c.tagName, text: c.textContent.trim(), popup: c.getAttribute('aria-haspopup'),
                    expanded: c.getAttribute('aria-expanded'), icon: c.querySelectorAll('svg.ae-ico').length,
                    h: r.height, sameRow: Math.abs((r.top + r.height / 2) - (lead.top + lead.height / 2)) <= 4,
                    selectInPage: !!d, selectValue: d.value, label: !!c.getAttribute('aria-label')}; })()"""), \
            page.locator("#compassDial").is_visible(), page.locator("#headingMenu").is_visible()
    (f, select_seen, menu_seen), errors, _ = _open(fn)
    assert errors == []
    assert f["tag"] == "BUTTON" and f["text"] == "lighthouse" and not EMOJI.search(f["text"])
    assert f["popup"] == "listbox" and f["expanded"] == "false" and f["icon"] == 1 and f["label"]
    assert f["h"] >= 30 and f["sameRow"]
    assert f["selectInPage"] and f["selectValue"] == "lighthouse" and select_seen is False
    assert menu_seen is False


def test_the_menu_mirrors_the_select_without_emoji():
    def fn(page):
        page.locator("#headingChip").click()
        page.wait_for_selector("#headingMenu [role='option']")
        return page.evaluate("""(() => { const m = document.getElementById('headingMenu'), r = m.getBoundingClientRect(),
            c = document.getElementById('headingChip').getBoundingClientRect();
            return {role: m.getAttribute('role'), expanded: document.getElementById('headingChip').getAttribute('aria-expanded'),
                    options: [...m.querySelectorAll('[role="option"]')].map(o => [o.dataset.value, o.textContent.trim(), o.getAttribute('aria-selected')]),
                    groups: [...m.querySelectorAll('.hm-group')].map(g => g.textContent.trim()),
                    below: r.top >= c.bottom - 1, onScreen: r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight,
                    text: m.textContent}; })()""")
    f, errors, _ = _open(fn)
    assert errors == []
    assert f["role"] == "listbox" and f["expanded"] == "true"
    assert f["options"] == [["", "No heading", "false"], ["lighthouse", "lighthouse", "true"],
                            ["orchard", "orchard", "false"], ["old road", "old road", "false"]]
    assert f["groups"] == ["closed corridors"]
    assert f["below"] and f["onScreen"] and not EMOJI.search(f["text"])


def test_choosing_drives_the_select_exactly_as_a_person_would():
    def fn(page):
        page.evaluate("window.__changes = []; document.getElementById('compassDial').addEventListener('change', "
                      "e => window.__changes.push([e.target.value, e.bubbles]))")
        page.locator("#headingChip").click()
        page.locator("#headingMenu [role='option'][data-value='orchard']").click()
        page.wait_for_function("window.__changes.length === 1")
        return page.evaluate("window.__changes"), page.locator("#headingMenu").is_visible()
    (changes, menu_seen), errors, calls = _open(fn)
    assert errors == []
    assert changes == [["orchard", True]] and menu_seen is False
    assert ("POST", "/api/compass") in calls              # the page's own change handler did the rest


def test_it_follows_the_select_when_something_else_changes_it():
    def fn(page):
        # the paths that already drive the select: a script sets it, and the list is rebuilt
        page.evaluate("const d = document.getElementById('compassDial'); d.add(new Option('Test', 'Test')); "
                      "d.value = 'Test'; d.dispatchEvent(new Event('change', {bubbles: true}));")
        page.wait_for_function("document.getElementById('headingName').textContent.trim() === 'Test'")
        page.locator("#headingChip").click()
        return page.evaluate("[...document.querySelectorAll('#headingMenu [role=\"option\"]')].map(o => o.dataset.value)")
    values, errors, _ = _open(fn)
    assert errors == [] and values[-1] == "Test" and values[0] == ""


def test_escape_and_a_click_outside_close_the_menu():
    def fn(page):
        chip = page.locator("#headingChip")
        chip.click()
        page.wait_for_selector("#headingMenu [role='option']")
        page.keyboard.press("Escape")
        a = (page.locator("#headingMenu").is_visible(), chip.get_attribute("aria-expanded"))
        chip.click()
        page.wait_for_selector("#headingMenu [role='option']")
        page.locator("#thread").click(position={"x": 5, "y": 5}, force=True)
        return a, (page.locator("#headingMenu").is_visible(), chip.get_attribute("aria-expanded"))
    (a, b), errors, _ = _open(fn)
    assert errors == [] and a == (False, "false") and b == (False, "false")
