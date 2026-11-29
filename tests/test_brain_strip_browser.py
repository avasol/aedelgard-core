"""PROTECTED — job brain-strip-1 (docs/SPEC_palace_convoy.md §10).

The brain-swap strip: one unbroken line of memory, coloured by which model
carried each stretch. Re-aimed 2026-11-27 (operator decision, Status page work,
step 4): the strip moved from the old Tower home page to the Brain & Drone door
of the shell. The assertions about the strip itself are unchanged."""
from __future__ import annotations

from _tower_page import open_page

CTX = {"body_version": "t", "shell_version": "", "signal_scripts": ["signal-bar.js", "signal-brain-strip.js"]}
TIMELINE = {"turns": 11, "unrecorded": 3, "models": ["opus", "sonnet"], "segments": [
    {"model": None, "from": "2026-03-01T09:00:00+00:00", "to": "2026-03-02T09:00:00+00:00", "turns": 3},
    {"model": "opus", "from": "2026-03-03T09:00:00+00:00", "to": "2026-03-09T09:00:00+00:00", "turns": 6},
    {"model": "sonnet", "from": "2026-03-10T09:00:00+00:00", "to": "2026-03-10T10:00:00+00:00", "turns": 1},
    {"model": "opus", "from": "2026-03-11T09:00:00+00:00", "to": "2026-03-11T09:30:00+00:00", "turns": 1}]}

READ = """[...document.querySelectorAll('#brainStrip .bs-seg')].map(e => ({
    w: e.getBoundingClientRect().width, model: e.dataset.model || '', title: e.getAttribute('title') || '',
    unknown: e.classList.contains('bs-unknown'), bg: getComputedStyle(e).backgroundColor}))"""


def _open(timeline, fn):
    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        page.locator("#mayaSidebar [data-door='connections']").click()
        return fn(page)
    return open_page("chat.html", "/", wrapped, ctx=CTX, viewport=(1280, 900), api={"/api/brain/timeline": timeline})


def test_one_segment_per_stretch_sized_by_its_turns():
    def fn(page):
        page.wait_for_selector("#brainStrip .bs-seg")
        strip = page.evaluate("document.getElementById('brainStrip').getBoundingClientRect().width")
        return page.evaluate(READ), strip
    (segs, strip), _, calls = _open(TIMELINE, fn)
    assert ("GET", "/api/brain/timeline") in calls
    assert [s["model"] for s in segs] == ["", "opus", "sonnet", "opus"]
    assert segs[1]["w"] > segs[0]["w"] > segs[2]["w"]                # 6 turns > 3 turns > 1 turn
    assert all(s["w"] >= 6 for s in segs)                            # the smallest stretch stays visible
    assert abs(sum(s["w"] for s in segs) - strip) <= 12              # one unbroken line, edge to edge


def test_the_same_brain_keeps_its_colour_and_unrecorded_is_said_plainly():
    def fn(page):
        page.wait_for_selector("#brainStrip .bs-seg")
        return page.evaluate(READ), page.locator("#brainStrip .bs-key").all_inner_texts()
    (segs, keys), _, _ = _open(TIMELINE, fn)
    assert segs[1]["bg"] == segs[3]["bg"] != segs[2]["bg"]
    assert segs[0]["unknown"] and not segs[1]["unknown"] and segs[0]["bg"] not in (segs[1]["bg"], segs[2]["bg"])
    assert "not recorded" in segs[0]["title"].lower() and "3" in segs[0]["title"]
    assert "opus" in segs[1]["title"] and "6" in segs[1]["title"] and "2026-03-03" in segs[1]["title"]
    assert [k.strip() for k in keys] == ["opus", "sonnet"]           # one legend entry per brain


def test_an_empty_journal_says_so():
    def fn(page):
        page.wait_for_function("document.getElementById('brainStrip') && document.getElementById('brainStrip').textContent.trim() !== ''")
        return page.locator("#brainStrip").inner_text(), page.locator("#brainStrip .bs-seg").count()
    (text, n), _, _ = _open({"turns": 0, "unrecorded": 0, "models": [], "segments": []}, fn)
    assert n == 0 and "no replies recorded yet" in text.lower()


def test_the_strip_is_served_from_its_own_file_and_stays_offline():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    js = (root / "tower/static/signal-brain-strip.js").read_text(encoding="utf-8")
    nav = (root / "tower/static/aedelgard-nav.js").read_text(encoding="utf-8")
    assert "AeBrainStrip.mount" in nav and '"brainStrip"' in nav
    assert "http://" not in js and "https://" not in js
    assert "innerHTML" not in js, "model names come from data: set them with textContent"
