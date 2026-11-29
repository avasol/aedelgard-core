"""The palace, walked — the 3D viewer boots, travels and reads in real Chromium.

Real page, real static assets (tests/_assets.py), stubbed /api/palace/* with
invented data. Asserts behaviour through the DOM and the viewer's own state:
what is drawn on the canvas is WebGL and is not pixel-asserted here."""
from __future__ import annotations

from _palace import run as _run, settle, state as _state


def test_boots_with_rooms_knowledge_and_legend():
    def fn(page):
        return {
            "rooms": page.locator(".pl-room").all_inner_texts(),
            "legend": page.locator("#palaceLegend button").all_inner_texts(),
            "entities": _state(page, "S.entities.map(e => e.name).sort()"),
            "panel": page.locator("#palacePanel").inner_text(),
            "gl": page.evaluate("!document.getElementById('palaceStage').classList.contains('pl-nogl')"),
        }
    out, errors, calls = _run(fn)
    assert errors == []
    assert out["gl"], "headless Chromium must give the viewer a WebGL context"
    assert [r.split("\n")[0] for r in out["rooms"]] == ["garden", "letters"]
    assert out["legend"] == ["projects", "people"]
    assert out["entities"] == ["garden", "lamp_room", "mira", "oskar", "tea"]
    assert "46 memories" in out["panel"]
    assert all(m == "GET" for m, _ in calls), "the viewer only ever reads"


def test_entering_a_room_loads_its_drawers_and_says_how_they_are_placed():
    def fn(page):
        page.locator(".pl-room", has_text="garden").click()
        page.wait_for_function("window.AedelgardPalace.state.roomByKey['agent\\u0000garden'].loaded")
        return (_state(page, "Object.keys(S.nodes).length"), page.locator("#palaceCrumbs").inner_text(),
                page.locator("#palacePanel").inner_text())
    (nodes, crumbs, panel), errors, _ = _run(fn)
    assert errors == []
    assert nodes == 40
    assert "garden" in crumbs and "40 drawers" in crumbs and "placed by vector" in crumbs
    assert "40 drawers in wing" in panel


def test_travel_from_drawer_to_neighbour_and_back_along_the_thread():
    def fn(page):
        page.evaluate("window.AedelgardPalace.select('garden-0')")
        page.wait_for_selector(".pl-text")
        first = page.locator(".pl-text").inner_text()
        hits = page.locator(".pl-hits button").count()
        page.keyboard.press("2")                      # the second-nearest lives in another room
        page.wait_for_function("window.AedelgardPalace.state.selected.id === 'letters-2'")
        page.wait_for_function("window.AedelgardPalace.state.roomByKey['agent\\u0000letters'].loaded")
        mid = (_state(page, "S.trail.slice()"), page.evaluate("location.hash"),
               page.locator("#palaceCrumbs").inner_text())
        page.keyboard.press("Backspace")
        page.wait_for_function("window.AedelgardPalace.state.selected.id === 'garden-0'")
        return first, hits, mid, _state(page, "S.trail.slice()")
    (first, hits, (trail, frag, crumbs), back), errors, _ = _run(fn)
    assert errors == []
    assert first == "The full text of garden-0." and hits == 2
    assert trail == ["garden-0", "letters-2"] and frag == "#d=letters-2" and "letters" in crumbs
    assert back == ["garden-0"]


def test_a_link_to_a_drawer_opens_on_it():
    out, errors, _ = _run(lambda page: (page.wait_for_selector(".pl-text").inner_text(),
                                        _state(page, "S.selected.exact")), fragment="#d=garden-7")
    assert errors == []
    assert out == ("The full text of garden-7.", True)   # it took its projected place in the room


def test_mentions_lead_into_the_knowledge_graph_and_back_to_memories():
    def fn(page):
        page.evaluate("window.AedelgardPalace.select('garden-0')")
        page.wait_for_selector(".pl-ents")
        kinds = page.evaluate("[...document.querySelectorAll('.pl-ents .pl-ent')].map(e => e.tagName + ':' + e.textContent)")
        page.locator(".pl-ents button", has_text="Mira").click()
        page.wait_for_selector(".pl-triples")
        facts = page.locator(".pl-triples li").all_inner_texts()
        page.locator("[data-find]").click()
        page.wait_for_selector("#palaceFound [data-go]")
        page.locator("#palaceFound [data-go]").click()
        page.wait_for_function("window.AedelgardPalace.state.selected && window.AedelgardPalace.state.selected.id === 'letters-3'")
        return kinds, facts, _state(page, "S.entity")
    (kinds, facts, entity), errors, _ = _run(fn)
    assert errors == []
    assert kinds == ["BUTTON:Mira", "SPAN:Nobody"]      # only names the graph knows are doors
    assert len(facts) == 2 and any("mira tends garden" in f and "current" in f for f in facts)
    assert entity is None


def test_hall_filter_and_layer_toggles_update_state():
    def fn(page):
        page.locator("#palaceLegend button", has_text="people").click()
        page.locator("#palaceLayers button", has_text="Knowledge").click()
        return (_state(page, "Object.keys(S.hidden)"), _state(page, "S.layers"),
                page.locator("#palaceLegend button", has_text="people").get_attribute("aria-pressed"))
    (hidden, layers, pressed), errors, _ = _run(fn)
    assert errors == []
    assert hidden == ["people"] and layers == {"drawers": True, "kg": False} and pressed == "false"


def test_phone_width_has_no_sideways_scroll_and_a_closable_sheet():
    def fn(page):
        page.evaluate("window.AedelgardPalace.select('garden-0')")
        page.wait_for_selector(".pl-text")
        wide = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        visible = page.locator("#palaceClose").is_visible()
        page.locator("#palaceClose").click()
        return wide, visible, _state(page, "S.selected")
    (wide, visible, selected), errors, _ = _run(fn, viewport=(375, 812))
    assert errors == []
    assert wide and visible and selected is None


# -- the seam plug-ins build on (docs/SPEC_palace_convoy.md section 0) --

def test_seam_overlays_filters_reveal_and_tools():
    def fn(page):
        page.evaluate("window.AedelgardPalace.enterRoom(window.AedelgardPalace.roomOf('agent', 'garden'))")
        page.wait_for_function("window.AedelgardPalace.roomOf('agent', 'garden').loaded")
        settle(page)
        base = _state(page, "({...S.drawn})")
        page.evaluate("""(() => { const P = window.AedelgardPalace;
            P.overlays.push(d => { d.line([0,0,0],[1,1,1],'#e8b878',1); d.point([0,0,0],'#e8b878',1,2); });
            P.filters.push(n => n.date > '2026-02-28' ? false : 1);
            P.invalidate(); })()""")
        settle(page)
        after = _state(page, "({...S.drawn})")
        revealed = page.evaluate("window.AedelgardPalace.reveal(['letters-1','letters-4','garden-0']).then(ns => ns.map(n => n.id + ':' + n.room.room))")
        page.evaluate("(() => { const b = document.createElement('button'); b.id = 'pluginTool'; window.AedelgardPalace.addTool(b); })()")
        ready = page.evaluate("new Promise(r => window.AedelgardPalace.whenReady(() => r('ready')))")
        return base, after, revealed, page.locator(".pl-tools #pluginTool").count(), ready
    (base, after, revealed, tool, ready), errors, calls = _run(fn)
    assert errors == []
    # 40 drawers, months 1..4 evenly: the filter hides the 20 dated after February
    assert after["points"] == base["points"] - 20 + 1 and after["lines"] == base["lines"] + 1
    assert revealed == ["letters-1:letters", "letters-4:letters", "garden-0:garden"]
    assert ("GET", "/api/palace/locate") in calls
    assert tool == 1 and ready == "ready"


def test_seam_ghost_scale_and_triple_filters():
    def fn(page):
        settle(page)
        base = _state(page, "({...S.drawn})")
        page.evaluate("""(() => { const P = window.AedelgardPalace;
            P.ghostScale.push(room => room.room === 'garden' ? 0 : 1);
            P.tripleFilters.push(t => t.to ? false : 1);
            P.invalidate(); })()""")
        settle(page)
        return base, _state(page, "({...S.drawn})")
    (base, after), errors, _ = _run(fn)
    assert errors == []
    assert after["points"] < base["points"]          # the garden's unopened cloud is gone
    assert after["lines"] == base["lines"] - 1       # the one ended fact is hidden
