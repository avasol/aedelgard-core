"""PROTECTED — job palace-dreams-1 (docs/SPEC_palace_convoy.md §8).

Dream arcs: the memories a reflection touched, joined in the order it touched
them. Ids only — the dream's own words never reach the screen."""
from __future__ import annotations

from _palace import run, settle, state

PLUGIN = ["palace-dreams.js"]
DREAMS = {"dreams": [
    {"turn": "r2", "ts": "2026-04-02T03:00:00+00:00", "ids": ["garden-7", "letters-2", "garden-21"]},
    {"turn": "r1", "ts": "2026-04-01T03:00:00+00:00", "ids": ["letters-5", "garden-14"]},
    {"turn": "r0", "ts": "2026-03-31T03:00:00+00:00", "ids": ["garden-1"]}]}       # one memory: no arc
API = {"/api/recall/dreams": DREAMS}
ARC_SEGMENTS = 12


def test_off_by_default_and_asks_for_nothing_until_switched_on():
    def fn(page):
        page.wait_for_selector("#palaceDreams")
        settle(page)
        return (page.locator("#palaceDreams").get_attribute("aria-pressed"), page.locator(".pl-tools #palaceDreams").count(),
                page.locator("#palaceDreams").inner_text())
    (pressed, in_tools, text), errors, calls = run(fn, plugins=PLUGIN, api=API)
    assert errors == []
    assert pressed == "false" and in_tools == 1 and "dream" in text.lower()
    assert ("GET", "/api/recall/dreams") not in calls


def test_switching_on_draws_one_arc_per_step_and_off_removes_them():
    def fn(page):
        page.wait_for_selector("#palaceDreams")
        settle(page)
        base = state(page, "({...S.drawn})")
        page.locator("#palaceDreams").click()
        page.wait_for_function("window.AedelgardPalaceDreams && window.AedelgardPalaceDreams.arcs === 3")
        settle(page)
        on = state(page, "({...S.drawn})")
        info = (page.locator("#palaceDreams").get_attribute("aria-pressed"), page.locator("#palaceDreamsNote").inner_text(),
                state(page, "['garden-7','letters-2','garden-21','letters-5','garden-14'].every(id => !!S.nodes[id])"))
        page.locator("#palaceDreams").click()
        page.wait_for_function("document.getElementById('palaceDreams').getAttribute('aria-pressed') === 'false'")
        settle(page)
        return base, on, info, state(page, "({...S.drawn})")
    (base, on, (pressed, note, on_map), off), errors, calls = run(fn, plugins=PLUGIN, api=API)
    assert errors == []
    # r2 has two steps, r1 one, r0 none: three arcs, each a curve of 12 segments
    assert on["lines"] == base["lines"] + 3 * ARC_SEGMENTS
    assert pressed == "true" and on_map is True
    assert "3" in note and "dream" in note.lower()          # three reflections
    assert off["lines"] == base["lines"]
    assert all(m == "GET" for m, _ in calls)


def test_an_arc_rises_above_the_straight_line_between_its_ends():
    def fn(page):
        page.wait_for_selector("#palaceDreams")
        page.evaluate("""(() => { const P = window.AedelgardPalace; window.__seg = [];
            const orig = P.overlays.slice();
            P.overlays.length = 0;
            orig.forEach(f => P.overlays.push(d => f({point: d.point, line: (a, b, c, al) => { window.__seg.push([a, b]); d.line(a, b, c, al); }})));
        })()""")
        page.locator("#palaceDreams").click()
        page.wait_for_function("window.AedelgardPalaceDreams && window.AedelgardPalaceDreams.arcs === 3")
        page.evaluate("window.__seg = []; window.AedelgardPalace.invalidate()")
        settle(page)
        return state(page, "({seg: window.__seg.slice(0, 12), a: S.nodes['garden-7'].pos, b: S.nodes['letters-2'].pos})")
    out, errors, _ = run(fn, plugins=PLUGIN, api=API)
    assert errors == [] and len(out["seg"]) == ARC_SEGMENTS
    near = lambda p, q: all(abs(p[i] - q[i]) < 1e-3 for i in range(3))
    assert near(out["seg"][0][0], out["a"]) and near(out["seg"][-1][1], out["b"])   # end to end
    mid = out["seg"][5][1]
    assert mid[1] > (out["a"][1] + out["b"][1]) / 2 + 0.5                            # and it bows upward


def test_no_dreams_says_so_and_draws_nothing():
    def fn(page):
        page.wait_for_selector("#palaceDreams")
        settle(page)
        base = state(page, "S.drawn.lines")
        page.locator("#palaceDreams").click()
        page.wait_for_function("document.getElementById('palaceDreamsNote').textContent.trim() !== ''")
        settle(page)
        return base, state(page, "S.drawn.lines"), page.locator("#palaceDreamsNote").inner_text()
    (base, after, note), errors, _ = run(fn, plugins=PLUGIN, api={"/api/recall/dreams": {"dreams": []}})
    assert errors == [] and after == base and "no dreams" in note.lower()
