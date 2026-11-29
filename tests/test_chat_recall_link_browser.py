"""PROTECTED — job chat-recall-link-1 (docs/SPEC_palace_convoy.md §3).

"Why did it say that?" — a reply's details name how many memories it recalled
and link to them in the palace (/palace#t=<turn>)."""
from __future__ import annotations

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page

INIT = ("window.streams=[];window.EventSource=class{constructor(u){this.url=u;this.readyState=1;"
        "streams.push(this);}close(){this.readyState=2;}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")


def _recall(args):
    if args.get("turn") == "t-1":
        return {"turn": "t-1", "recalls": [
            {"seq": 1, "query": "roses", "hits": [{"id": "d1"}, {"id": "d2"}]},
            {"seq": 2, "query": "garden", "hits": [{"id": "d2"}, {"id": "d3"}]}]}
    return {"turn": args.get("turn"), "recalls": []}


API = {
    "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
    "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []}, "/api/thinking/level": LEVEL,
    "/api/thinking": {"on": True}, "/api/chat/active": {"alive": False},
    "/api/approvals": {"pending": [], "closed": []},
    "/api/cascade/summary": {"counts": {"t-1": 3, "t-2": 1}},
    "/api/cascade": lambda args: {"turn": args.get("turn"), "steps": []},
    "/api/recall": _recall,
}


def _open(fn):
    return open_page("chat.html", "/", fn, ctx={"body_version": "t", "shell_version": ""},
                     api=API, viewport=(1280, 900), init_script=INIT)


def test_details_link_to_the_recalled_memories_in_the_palace():
    def fn(page):
        page.wait_for_selector("button.ts-details")
        page.locator("button.ts-details").nth(0).click()            # the reply of turn t-1
        link = page.wait_for_selector(".turn-details a.recall-link")
        return link.get_attribute("href"), link.inner_text(), page.locator(".turn-details a.recall-link").count()
    (href, text, count), errors, calls = _open(fn)
    assert errors == []
    assert href == "/palace#t=t-1"
    assert "3" in text and "memor" in text.lower()                  # three distinct drawers across both recalls
    assert count == 1
    assert ("GET", "/api/recall") in calls


def test_a_reply_that_recalled_nothing_gets_no_link_and_is_asked_once():
    def fn(page):
        page.wait_for_selector("button.ts-details")
        second = page.locator("button.ts-details").nth(1)           # the reply of turn t-2
        second.click()
        page.wait_for_timeout(600)
        none = page.locator(".turn-details a.recall-link").count()
        second.click()                                              # close
        second.click()                                              # and open again
        page.wait_for_timeout(400)
        return none, second.get_attribute("aria-expanded")
    (none, expanded), errors, calls = _open(fn)
    assert errors == []
    assert none == 0 and expanded == "true"
    assert calls.count(("GET", "/api/recall")) == 1                 # lazy, and fetched once per reply


def test_nothing_is_fetched_until_a_human_opens_the_details():
    def fn(page):
        page.wait_for_selector("button.ts-details")
        page.wait_for_timeout(500)
        return True
    _, errors, calls = _open(fn)
    assert errors == [] and ("GET", "/api/recall") not in calls
