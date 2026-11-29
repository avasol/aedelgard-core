"""PROTECTED — job palace-time-1 (docs/SPEC_palace_convoy.md §6).

A month slider replays the palace: drawers appear when filed, facts when they
begin. Fixture (tests/_palace.py): garden has 10 drawers in each of
2026-01..04; facts begin 2026-01, 2026-02 and 2026-04."""
from __future__ import annotations

from _palace import run, settle, state

PLUGIN = ["palace-time.js"]
TIMELINE = {"months": ["2026-01", "2026-02", "2026-03", "2026-04"], "rooms": [
    {"wing": "agent", "room": "garden", "counts": [10, 10, 10, 10]},
    {"wing": "agent", "room": "letters", "counts": [2, 2, 1, 1]}]}
API = {"/api/palace/timeline": TIMELINE}

SET = """(i) => { const el = document.getElementById('palaceTime'); el.value = String(i);
                  el.dispatchEvent(new Event('input', {bubbles: true})); }"""


def _drawn_at(page, i):
    page.evaluate(SET, i)
    settle(page)
    return state(page, "({...S.drawn})"), page.locator("#palaceTimeLabel").inner_text()


def test_slider_spans_the_months_and_starts_at_now():
    def fn(page):
        page.wait_for_selector("#palaceTime")
        el = page.locator("#palaceTime")
        return (el.get_attribute("type"), el.get_attribute("min"), el.get_attribute("max"), el.input_value(),
                page.locator("#palaceTimeLabel").inner_text(), page.locator(".pl-tools #palaceTime").count(),
                page.locator("#palaceTime").get_attribute("aria-label"))
    out, errors, calls = run(fn, plugins=PLUGIN, api=API)
    assert errors == []
    assert out[:4] == ("range", "0", "3", "3") and out[4] == "2026-04" and out[5] == 1 and out[6]
    assert ("GET", "/api/palace/timeline") in calls


def test_moving_back_hides_what_had_not_been_filed_yet():
    def fn(page):
        page.wait_for_selector("#palaceTime")
        page.evaluate("window.AedelgardPalace.enterRoom(window.AedelgardPalace.roomOf('agent', 'garden'))")
        page.wait_for_function("window.AedelgardPalace.roomOf('agent', 'garden').loaded")
        return [_drawn_at(page, i) for i in (3, 1, 0, 3)]
    (now, feb, jan, again), errors, _ = run(fn, plugins=PLUGIN, api=API)
    assert errors == []
    assert [x[1] for x in (now, feb, jan, again)] == ["2026-04", "2026-02", "2026-01", "2026-04"]
    # an opened room: exactly the drawers dated after the chosen month vanish.
    # letters is unopened: its cloud thins too, so points fall by AT LEAST those.
    assert now[0]["points"] - feb[0]["points"] >= 20
    assert feb[0]["points"] - jan[0]["points"] >= 10
    # facts: April's is not yet true in February; February's not yet in January
    assert feb[0]["lines"] == now[0]["lines"] - 1
    assert jan[0]["lines"] == now[0]["lines"] - 2
    assert again[0] == now[0]                               # and it all comes back


def test_an_unopened_room_thins_with_its_own_history():
    def fn(page):
        page.wait_for_selector("#palaceTime")
        return [_drawn_at(page, i)[0]["points"] for i in (0, 1, 3)]
    (jan, feb, now), errors, _ = run(fn, plugins=PLUGIN, api=API)
    assert errors == [] and jan < feb < now


def test_play_steps_forward_to_now_and_stops():
    def fn(page):
        page.wait_for_selector("#palaceTimePlay")
        page.evaluate(SET, 0)
        page.locator("#palaceTimePlay").click()
        page.wait_for_function("document.getElementById('palaceTime').value === '3'", timeout=8000)
        page.wait_for_timeout(900)
        return page.locator("#palaceTime").input_value(), page.locator("#palaceTimePlay").get_attribute("aria-pressed")
    out, errors, _ = run(fn, plugins=PLUGIN, api=API)
    assert errors == [] and out == ("3", "false")


def test_no_history_no_slider():
    def fn(page):
        settle(page)
        page.wait_for_timeout(300)
        return page.locator("#palaceTime").count()
    n, errors, _ = run(fn, plugins=PLUGIN, api={"/api/palace/timeline": {"months": [], "rooms": []}})
    assert errors == [] and n == 0
