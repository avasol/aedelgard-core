"""PROTECTED — job palace-corridor-1 (docs/SPEC_palace_convoy.md §7).

Pick a heading and its drawers light up as one path through the rooms."""
from __future__ import annotations

from _palace import located, run, settle, state

PLUGIN = ["palace-corridor.js"]
PATH = ["garden-2", "garden-11", "letters-0", "garden-30", "letters-5"]     # in filing order
CORRIDORS = [{"name": "lighthouse", "count": 5, "first": "2026-01-10", "last": "2026-04-10"},
             {"name": "orchard", "count": 2, "first": "2026-02-10", "last": "2026-02-10"}]


def _corridor(args):
    if args.get("name") == "lighthouse":
        return {"name": "lighthouse", "count": 5, "shown": 5, "drawers": [located(i) for i in PATH]}
    return {"name": args.get("name"), "count": 2, "shown": 2, "drawers": [located("garden-1"), located("garden-5")]}


API = {"/api/palace/corridors": CORRIDORS, "/api/palace/corridor": _corridor}

PICK = """(v) => { const el = document.getElementById('palaceCorridor'); el.value = v;
                  el.dispatchEvent(new Event('change', {bubbles: true})); }"""


def test_picker_lists_the_headings_with_a_way_back():
    def fn(page):
        page.wait_for_selector("#palaceCorridor option:nth-child(3)", state="attached")
        return (page.evaluate("[...document.querySelectorAll('#palaceCorridor option')].map(o => [o.value, o.textContent])"),
                page.locator(".pl-tools #palaceCorridor").count(), page.locator("#palaceCorridor").get_attribute("aria-label"))
    (opts, in_tools, label), errors, calls = run(fn, plugins=PLUGIN, api=API)
    assert errors == []
    assert [o[0] for o in opts] == ["", "lighthouse", "orchard"]
    assert "5" in opts[1][1] and "lighthouse" in opts[1][1]            # name and drawer count
    assert in_tools == 1 and label
    assert ("GET", "/api/palace/corridors") in calls


def test_choosing_a_heading_lights_its_path_and_dims_the_rest():
    def fn(page):
        page.wait_for_selector("#palaceCorridor option:nth-child(3)", state="attached")
        page.evaluate("window.AedelgardPalace.enterRoom(window.AedelgardPalace.roomOf('agent', 'garden'))")
        page.wait_for_function("window.AedelgardPalace.roomOf('agent', 'garden').loaded")
        settle(page)
        base = state(page, "({...S.drawn})")
        page.evaluate(PICK, "lighthouse")
        page.wait_for_function("window.AedelgardPalaceCorridor && window.AedelgardPalaceCorridor.name === 'lighthouse' && window.AedelgardPalaceCorridor.ids.length === 5")
        settle(page)
        lit = state(page, "({...S.drawn})")
        dim = state(page, "P.filters.map(f => [f(S.nodes['garden-2']), f(S.nodes['garden-4'])])")
        note = page.locator("#palaceCorridorNote").inner_text()
        on_map = state(page, "['letters-0','letters-5'].every(id => !!S.nodes[id])")
        frag = page.evaluate("location.hash")
        page.evaluate(PICK, "")
        page.wait_for_function("window.AedelgardPalaceCorridor.name === ''")
        settle(page)
        return base, lit, dim, note, on_map, frag, state(page, "({...S.drawn})"), page.evaluate("location.hash")
    (base, lit, dim, note, on_map, frag, cleared, frag2), errors, _ = run(fn, plugins=PLUGIN, api=API)
    assert errors == []
    assert lit["lines"] == base["lines"] + 4                 # one path, drawer to drawer, in filing order
    assert on_map is True                                    # its drawers in an unopened room are placed too
    on, off = dim[-1]                                        # the plug-in's own filter
    assert on in (1, None, True) and isinstance(off, (int, float)) and 0 < off <= 0.2
    assert "5" in note and "lighthouse" in note
    assert frag == "#c=lighthouse" and frag2 == ""
    assert cleared["lines"] == base["lines"]


def test_a_heading_in_the_address_is_chosen_on_arrival():
    def fn(page):
        page.wait_for_function("window.AedelgardPalaceCorridor && window.AedelgardPalaceCorridor.ids.length === 5")
        return page.locator("#palaceCorridor").input_value()
    value, errors, _ = run(fn, plugins=PLUGIN, api=API, fragment="#c=lighthouse")
    assert errors == [] and value == "lighthouse"


def test_no_headings_no_picker():
    def fn(page):
        settle(page)
        page.wait_for_timeout(300)
        return page.locator("#palaceCorridor").count()
    n, errors, _ = run(fn, plugins=PLUGIN, api={"/api/palace/corridors": []})
    assert errors == [] and n == 0
