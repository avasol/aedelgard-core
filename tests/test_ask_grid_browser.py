"""THE ANSWER GRID and YOUR OWN PILLS in the real chat page (chromium)."""
import json
import os
from pathlib import Path

import pytest

from _tower_page import open_page

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ["signal-bar.js", "signal-ask-grid.js", "signal-pill-edit.js"]
REPLY = ("Three things to settle before the release.\n\n"
         "[[ask: Release 1.31 @ release]]\n"
         "- We ship 1.31 on Friday, not before\n"
         "- The changelog stays to five lines\n"
         "- The Routines door moves under Memory\n"
         "[[/ask]]\n\n"
         "[[options: Show me the diff | Wait a day]]")
HISTORY = [{"role": "user", "text": "Where are we?", "ts": "2026-12-22T18:00:00Z"},
           {"role": "assistant", "text": REPLY, "ts": "2026-12-22T18:00:05Z", "turn": "t1"}]
STATE = {"ok": True, "grids": {}, "headings": ["release", "general"], "active": "general"}
SHOTS = os.environ.get("ASK_GRID_SHOTS")


def _api(posted):
    def answer(args, method="GET"):
        posted.append("answer")
        return {"ok": True, "id": "x", "held": False, "sealed": ["release/a"], "heading": "release",
                "message": "My answers to \u201cRelease 1.31\u201d (grid x):\n\u2713 Yes \u2014 We ship"}
    return {"/api/history": {"history": HISTORY}, "/api/chat/active": {"alive": False},
            "/api/ask-grid/state": STATE, "/api/ask-grid/answer": answer}


def _shot(page, name):
    if SHOTS:
        page.locator(".ag").screenshot(path=str(Path(SHOTS) / name))


def test_grid_renders_and_sends(tmp_path):
    posted = []

    def run(page):
        page.wait_for_selector(".ag .ag-row")
        text = page.evaluate("document.getElementById('thread').innerText")
        rows = page.locator(".ag .ag-row").count()
        heading = page.locator(".ag select").input_value()
        _shot(page, "grid-desktop.png")
        page.locator(".ag .ag-row").nth(0).locator("button[data-a=yes]").click()
        page.keyboard.press("n")   # focus moved to row 2: N answers it
        page.locator(".ag .ag-row").nth(2).locator("button[data-a=later]").click()
        count = page.locator(".ag-count").inner_text()
        _shot(page, "grid-answered.png")
        page.locator(".ag-send").click()
        page.wait_for_timeout(300)
        return text, rows, heading, count

    (text, rows, heading, count), errors, calls = open_page(
        run, ctx={"signal_scripts": SCRIPTS}, api=_api(posted))
    assert not errors, errors
    assert "[[ask" not in text and "[[/ask]]" not in text
    assert rows == 3 and heading == "release"
    assert count == "3 of 3 answered"
    assert posted == ["answer"]
    assert ("POST", "/api/chat/send") in calls or ("POST", "/api/chat") in calls


def test_explain_holds_the_rest():
    def run(page):
        page.wait_for_selector(".ag .ag-row")
        page.locator(".ag .ag-row").nth(0).locator("button[data-a=yes]").click()
        page.locator(".ag .ag-row").nth(1).locator("button[data-a=explain]").click()
        _shot(page, "grid-explain.png")
        return page.locator(".ag-send").inner_text(), page.locator(".ag-hold").inner_text()

    (label, hold), errors, _ = open_page(run, ctx={"signal_scripts": SCRIPTS}, api=_api([]))
    assert not errors, errors
    assert label == "Ask to explain" and "holds every other row" in hold


def test_phone_rows_fit():
    def run(page):
        page.wait_for_selector(".ag .ag-row")
        _shot(page, "grid-phone.png")
        return page.evaluate("""(() => {
          const box = document.querySelector('.ag').getBoundingClientRect();
          return Array.from(document.querySelectorAll('.ag-seg button')).every(b => {
            const r = b.getBoundingClientRect(); return r.right <= box.right + 0.5 && r.height >= 38; });
        })()""")

    ok, errors, _ = open_page(run, ctx={"signal_scripts": SCRIPTS}, api=_api([]), viewport=(390, 844))
    assert not errors, errors
    assert ok


def test_pills_can_be_edited():
    def run(page):
        page.wait_for_selector(".pills .pe-toggle")
        page.locator(".pills .pe-toggle").click()
        page.locator(".pills .pill").nth(1).locator(".pe-x").click()
        page.locator(".pills .pe-add").fill("Ship it tonight")
        page.locator(".pills .pe-add").press("Enter")
        page.locator(".pills .pill").nth(0).click()        # editing: words go to the composer
        composer = page.locator("#input").input_value()
        if SHOTS:
            page.locator(".pills").screenshot(path=str(Path(SHOTS) / "pills-editing.png"))
        labels = page.evaluate("Array.from(document.querySelectorAll('.pills .pill')).map(b => b.title)")
        return composer, labels

    (composer, labels), errors, calls = open_page(run, ctx={"signal_scripts": SCRIPTS}, api=_api([]))
    assert not errors, errors
    assert composer == "Show me the diff"
    assert labels == ["Show me the diff", "Ship it tonight"]
    assert ("POST", "/api/chat/send") not in calls


def test_pill_edits_survive_a_reload():
    kept = {}
    api = _api([])
    api["/api/pill-edits"] = lambda args, method="GET": {"ok": True, "edits": kept}

    def run(page):
        def on_request(req):
            if req.url.endswith("/api/pill-edits") and req.method == "POST":
                body = json.loads(req.post_data)
                kept[body["key"]] = {"removed": body["removed"], "added": body["added"]}
        page.on("request", on_request)
        page.wait_for_selector(".pills .pe-toggle")
        page.locator(".pills .pe-toggle").click()
        page.locator(".pills .pill").nth(1).locator(".pe-x").click()
        page.locator(".pills .pe-add").fill("Ship it tonight")
        page.locator(".pills .pe-add").press("Enter")
        page.wait_for_timeout(200)
        page.reload()
        page.wait_for_selector(".pills .pe-own")
        return page.evaluate("Array.from(document.querySelectorAll('.pills .pill')).map(b => b.title)")

    labels, errors, _ = open_page(run, ctx={"signal_scripts": SCRIPTS}, api=api)
    assert not errors, errors
    assert labels == ["Show me the diff", "Ship it tonight"]
    assert len(kept) == 1 and next(iter(kept)).startswith("h:")
