"""Tower rhythm — the measured spacing pass of 2026-11-05.

Every bound here is a RANGE read off two real screenshots measured at the same
1120x1404 viewport: the running Tower, and a UI proposal drawn over it. The
proposal is not authority — it is evidence, and it agrees with a plain reading
of the current window (cards almost touch; body text is slightly tight).

Bands, not points: a value is pinned only where the picture pins it. The upper
bounds exist so 'make it pass' cannot be satisfied by inflating a number.

WHY THIS FILE CARRIES ITS OWN RUNNER
`tests/_fidelity.py` routes every request that is not a known API path to `{}`
with a JSON content-type — including `/static/aedelgard-chat.css`. The browser
therefore parses zero rules from the shared sheet, and all ~27 browser tests
observe only the inline <style> blocks in chat.html. The prose leading lives
in the SHEET, so a geometry assertion made through that harness cannot see it
(measured: `.body` renders 16px/normal instead of 15.5px/1.72). This runner
serves the real sheet, in its real order (link first, inline after), so the
numbers below are the numbers that ship.

Not covered here, deliberately: the column's centring and the width of the
zero-sum cockpit. That is a product ruling, not a rhythm fix.
"""
import json
import re
from pathlib import Path

import pytest

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SHEET = ROOT / "tower" / "static" / "aedelgard-chat.css"
CHAT = ROOT / "tower" / "templates" / "chat.html"
TS = "2026-11-05T13:06:30+00:00"
STATUS = {"heading": "aedelgard", "model": "claude-x", "model_source": "measured",
          "context_tokens": 63525, "context_window": 1000000}
MODEL = {"provider": "anthropic", "current": "claude-x",
         "models": [{"id": "claude-x", "label": "Claude X", "provider": "anthropic"}],
         "catalogue": {}}
DRONE = {"selected": {"id": "flash", "model": "drone-flash"}, "running": 0,
         "waiting": 0, "qualified": True, "keyed": True}
LEVEL = {"level": "medium", "budget": 4096, "levels": ["off", "low", "medium"],
         "source": "unknown"}


def _history():
    return [
        {"role": "user", "origin": "user", "text": "How is the garden today?", "ts": TS,
         "id": "j1"},
        {"role": "assistant", "origin": "mind", "text": "The roses are open.", "ts": TS,
         "id": "j2", "turn": "t-1", "display_body": "The roses are open.", "status": STATUS},
        {"role": "user", "origin": "system", "text": "[SYSTEM:WAKE:TEST] resume", "ts": TS,
         "id": "j3"},
        {"role": "assistant", "origin": "mind", "text": "Resumed.", "ts": TS, "id": "j4",
         "turn": "t-2", "display_body": "Resumed.", "status": STATUS},
    ]


def run(fn):
    """Render the Tower with the REAL sheet served, and hand back the page."""
    from jinja2 import Template

    html = Template(CHAT.read_text()).render(body_version="t", shell_version="")
    hist = _history()
    errors = []

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path == "/":
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/history":
            payload = {"history": hist}
        elif path == "/api/model":
            payload = MODEL
        elif path == "/api/drone":
            payload = DRONE
        elif path == "/api/drone/tide":
            payload = {"at_work": 0, "stalled": 0, "groups": []}
        elif path == "/api/thinking/level":
            payload = LEVEL
        elif path == "/api/thinking":
            payload = {"on": True}
        elif path == "/api/cascade/summary":
            payload = {"counts": {"t-1": 3}}
        elif path == "/api/chat/active":
            payload = {"alive": False}
        else:
            payload = {}
        return r.fulfill(content_type="application/json", body=json.dumps(payload))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 900},
                                      timezone_id="Europe/Stockholm")
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script(
                'window.streams=[];window.EventSource=class{constructor(u){this.url=u;'
                'this.readyState=1;streams.push(this);}close(){this.readyState=2;}};'
                'EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;')
            page.route("**/*", route)
            page.goto("http://body.test/")
            page.wait_for_timeout(900)
            return fn(page), errors
        finally:
            browser.close()


def px(v):
    m = re.match(r"(-?[\d.]+)px", v or "")
    return float(m.group(1)) if m else 0.0


RHYTHM_JS = """(()=>{
  return Array.from(document.querySelectorAll('.msg')).map(m=>{
    const c=getComputedStyle(m), r=m.getBoundingClientRect();
    const b=m.querySelector('.body'), bc=b?getComputedStyle(b):null;
    return {cls:m.className, top:r.top, bottom:r.bottom,
            pl:c.paddingLeft, pr:c.paddingRight, pt:c.paddingTop, pb:c.paddingBottom,
            fs: bc?bc.fontSize:null, lh: bc?bc.lineHeight:null};});})()"""


def _cards(page):
    page.wait_for_selector(".msg", timeout=5000)
    cards = page.evaluate(RHYTHM_JS)
    assert len(cards) >= 4, cards
    return cards


def test_the_sheet_is_actually_served_or_this_file_measures_nothing():
    """The guard on the guard: if the sheet 404s, every number below is a lie."""
    sheets, errors = run(lambda p: p.evaluate(
        """Array.from(document.styleSheets).map(s=>{try{
             return [s.href, s.cssRules.length]}catch(e){return [s.href,'BLOCKED']}})"""))
    assert errors == []
    served = {h: n for h, n in sheets if h}
    assert any(h.endswith("aedelgard-chat.css") and n > 50 for h, n in served.items()), served


def test_cards_are_visibly_separated_not_touching():
    """Consecutive cards must read as separate objects, not a stacked list."""
    cards, errors = run(_cards)
    assert errors == []
    ordered = sorted(cards, key=lambda c: c["top"])
    for a, b in zip(ordered, ordered[1:]):
        gap = b["top"] - a["bottom"]
        assert 18 <= gap <= 34, (a["cls"], b["cls"], f"gap={gap}")


def test_card_inset_holds_the_ink_clear_of_the_border():
    """Text must not crowd the card's own frame."""
    cards, errors = run(_cards)
    assert errors == []
    for c in cards:
        left, right = px(c["pl"]), px(c["pr"])
        assert 17 <= left <= 26, (c["cls"], f"padding-left={left}")
        assert 17 <= right <= 26, (c["cls"], f"padding-right={right}")


def test_body_leading_gives_the_lines_air():
    """The prose pitch — the vertical rhythm a reader actually feels."""
    cards, errors = run(_cards)
    assert errors == []
    for c in cards:
        lh, fs = px(c["lh"]), px(c["fs"])
        assert fs > 0, c["cls"]
        assert 1.78 <= lh / fs <= 1.95, (c["cls"], f"ratio={lh / fs:.3f}")


def test_the_rhythm_is_uniform_across_every_card_kind():
    """user, assistant and system cards carry one rhythm, not three."""
    cards, errors = run(_cards)
    assert errors == []
    for prop in ("pl", "pr", "pt", "pb", "fs", "lh"):
        vals = {round(px(c[prop]), 1) for c in cards}
        assert len(vals) == 1, (prop, vals)


def test_the_window_does_not_shadow_the_sheet_on_leading():
    """The sheet is where leading lives; a second copy here is how drift starts."""
    src = CHAT.read_text()
    live = [ln for ln in src.splitlines()
            if "line-height" in ln and re.search(r"\.body\b", ln)]
    assert not live, ("chat.html re-declares .body leading; the sheet owns it", live)
