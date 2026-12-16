"""Scars on the palace map (tower/static/palace-scars.js): red pins where each
scar was earned, crossings joined by a red trail, the scar read in the panel."""
from __future__ import annotations

from _palace import located, run, settle, state

PLUGIN = ["palace-scars.js"]


def crossing(day, corridor, place, denied=1, would=0):
    return {"day": day, "corridor": corridor, "first": day + "T10:00:00+00:00", "last": day + "T10:00:00+00:00",
            "at": day + "T10:00:00", "fires": denied + would, "denied": denied, "would_deny": would,
            "name": "no private names", "reason": "S004: a private name in the diff",
            "command": "git push origin main", "place": located(place) if place else None}


SCARS = {"fires_total": 5, "placed": 3, "unplaced": 1, "scars": [
    {"id": "S004", "text": "Before git push to a public repo -> check for <b>private</b> names.",
     "promoted": "2026-02-10", "corridor": "lighthouse", "standing": True,
     "place": located("garden-1"), "place_how": "names_it",
     "evidence": [located("garden-5"), located("garden-1")],
     "crossings": [crossing("2026-03-10", "orchard", "letters-2"),
                   crossing("2026-04-10", "", "garden-3", 0, 2),
                   crossing("2026-04-12", "", None)]},
    {"id": "S007", "text": "Before rm -rf -> name the directory.", "promoted": "2026-03-10",
     "corridor": "", "standing": True, "place": located("letters-4"), "place_how": "filed_that_day",
     "evidence": [], "crossings": []},
]}
API = {"/api/palace/scars": SCARS}
READY = "document.getElementById('palaceScars') && window.AedelgardPalace.state.nodes['letters-2']"


def test_pins_and_trails_are_drawn_and_the_tool_counts_the_scars():
    def fn(page):
        page.wait_for_function(READY)
        settle(page)
        on = state(page, "({...S.drawn})")
        page.click("#palaceScars")                 # the list opens
        page.wait_for_selector("#palacePanel [data-scar='S007']")
        page.click("#palaceScars")                 # a second press puts the pins away
        page.wait_for_function("document.getElementById('palaceScars').getAttribute('aria-pressed') === 'false'")
        settle(page)
        return (on, state(page, "({...S.drawn})"), page.locator("#palaceScars").inner_text(),
                page.locator("#palaceScarsNote").inner_text())
    (on, off, label, note), errors, calls = run(fn, plugins=PLUGIN, api=API)
    assert errors == []
    assert ("GET", "/api/palace/scars") in calls
    # S004: stem + 2 trail segments; S007: stem. Points: glow, star and ring per pin;
    # glow and point per placed crossing.
    assert on["lines"] - off["lines"] == 4
    assert on["points"] - off["points"] == 2 * 3 + 2 * 2
    assert "2" in label and "3 crossings pinned" in note and "1 with no drawer" in note


def test_choosing_a_scar_reads_why_and_its_crossings_and_dims_the_rest():
    def fn(page):
        page.wait_for_function(READY)
        page.click("#palaceScars")
        page.click("#palacePanel [data-scar='S004']")
        page.wait_for_selector("#palacePanel .pl-scar-xs")
        settle(page)
        dim = state(page, "P.filters.map(f => [f(S.nodes['garden-1']), f(S.nodes['letters-2']), f(S.nodes['letters-4'])])")
        panel = page.locator("#palacePanel").text_content()
        html = page.locator("#palacePanel .pl-title").inner_html()
        frag = page.evaluate("location.hash")
        page.click("#palacePanel .pl-scar-xs [data-go='letters-2']")       # off to the drawer itself
        page.wait_for_function("window.AedelgardPalace.state.selected && window.AedelgardPalace.state.selected.id === 'letters-2'")
        return dim, panel, html, frag
    (dim, panel, html, frag), errors, calls = run(fn, plugins=PLUGIN, api=API)
    assert errors == []
    assert dim[0] == [None, None, 0.14]                # the scar's own places stay lit; S007's dims
    assert "S004" in panel and "Where it was earned" in panel and "Crossings since · 3" in panel
    assert "orchard" in panel and "git push origin main" in panel and "blocked 1" in panel
    assert "would have blocked 2" in panel and "Nothing was filed that day" in panel
    assert "&lt;b&gt;private&lt;/b&gt;" in html          # the scar's words are text, never markup
    assert frag == "#s=S004"
    assert ("GET", "/api/palace/drawer") in calls


def test_the_address_opens_a_scar_and_no_scars_adds_no_tool():
    def fn(page):
        page.wait_for_selector("#palacePanel .pl-scar-eye")
        return page.locator("#palacePanel").text_content()
    panel, errors, _ = run(fn, plugins=PLUGIN, api=API, fragment="#s=S007")
    assert errors == [] and "Before rm -rf" in panel and "has not fired" in panel

    def none(page):
        page.wait_for_timeout(300)
        return page.locator("#palaceScars").count()
    count, errors, calls = run(none, plugins=PLUGIN, api={"/api/palace/scars": {"scars": []}})
    assert errors == [] and count == 0 and ("GET", "/api/palace/scars") in calls
