"""PROTECTED — job palace-recall-1 (docs/SPEC_palace_convoy.md §4).

/palace#t=<turn> lights up the drawers the mind recalled for that reply."""
from __future__ import annotations

from _palace import run, settle, state

PLUGIN = ["palace-recall.js"]
RECALL = {"turn": "turn_abc", "recalls": [
    {"seq": 1, "query": "kettle", "hits": [{"id": "garden-3"}, {"id": "letters-1"}, {"id": "garden-9"}]},
    {"seq": 2, "query": "bench", "hits": [{"id": "garden-3"}, {"id": "letters-4"}]}]}
IDS = ["garden-3", "letters-1", "garden-9", "letters-4"]        # first-seen order, no repeats


def _api(body):
    return {"/api/recall": lambda args: body if args.get("turn") == "turn_abc" else {"turn": args.get("turn"), "recalls": []}}


def test_turn_link_reveals_the_recalled_drawers_and_lists_them():
    def fn(page):
        page.wait_for_selector(".pl-recall button[data-go]")
        settle(page)
        return {
            "listed": page.evaluate("[...document.querySelectorAll('.pl-recall button[data-go]')].map(b => b.dataset.go)"),
            "on_map": state(page, "['garden-3','letters-1','garden-9','letters-4'].every(id => !!S.nodes[id])"),
            "heading": page.locator(".pl-recall").inner_text(),
            "api": state(page, "({turn: window.AedelgardPalaceRecall.turn, ids: window.AedelgardPalaceRecall.ids})"),
            "drawn": state(page, "({...S.drawn})"),
        }
    out, errors, calls = run(fn, plugins=PLUGIN, api=_api(RECALL), fragment="#t=turn_abc")
    base, _, _ = run(lambda page: (settle(page), state(page, "({...S.drawn})"))[1], plugins=PLUGIN, api=_api(RECALL))
    assert errors == []
    assert out["listed"] == IDS and out["on_map"] is True
    assert "4" in out["heading"] and "recalled" in out["heading"].lower()
    assert out["api"] == {"turn": "turn_abc", "ids": IDS}
    # one thread per step of each recall, in the order recalled: (3-1) + (2-1)
    assert out["drawn"]["lines"] == base["lines"] + 3
    assert ("GET", "/api/recall") in calls and all(m == "GET" for m, _ in calls)


def test_a_listed_memory_opens_like_any_other():
    def fn(page):
        page.wait_for_selector(".pl-recall button[data-go]")
        page.locator(".pl-recall button[data-go='letters-1']").click()
        page.wait_for_function("window.AedelgardPalace.state.selected && window.AedelgardPalace.state.selected.id === 'letters-1'")
        return page.locator(".pl-text").inner_text()
    text, errors, _ = run(fn, plugins=PLUGIN, api=_api(RECALL), fragment="#t=turn_abc")
    assert errors == [] and text == "The full text of letters-1."


def test_a_turn_that_recalled_nothing_says_so():
    def fn(page):
        page.wait_for_selector(".pl-recall")
        return page.locator(".pl-recall").inner_text(), page.locator(".pl-recall button[data-go]").count()
    (text, n), errors, _ = run(fn, plugins=PLUGIN, api=_api(RECALL), fragment="#t=turn_zzz")
    assert errors == [] and n == 0 and "no memories were recalled" in text.lower()


def test_without_a_turn_in_the_address_the_plugin_stays_silent():
    def fn(page):
        settle(page)
        return page.locator(".pl-recall").count()
    n, errors, calls = run(fn, plugins=PLUGIN, api=_api(RECALL))
    assert errors == [] and n == 0 and ("GET", "/api/recall") not in calls
