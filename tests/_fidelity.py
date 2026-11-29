"""Shared real-chromium harness for Convoy 9 (docs/SPEC_convoy9.md).

Renders the Tower at 1280x900 against stubbed APIs and hands the page to a test.
Fixtures carry invented text only.

THE SHEET IS SERVED, NOT STUBBED (I-031, fixed 2026-11-05).
Until today every request that was not a known API path was answered with `{}`
and a JSON content-type — including `/static/aedelgard-chat.css`. The browser
therefore parsed ZERO rules from the shared sheet and every geometry assertion
in this file measured only chat.html's inline <style> blocks (measured: the
prose `.body` computed 16px/normal instead of the shipped 15.5px/1.8). Real
`/static/*` files are now served from disk with the right content-type; the
JSON stub remains for unknown API paths only. See tests/test_no_stubbed_assets.py,
which fails if a local asset is ever answered with `{}` again."""
import json
import re
from pathlib import Path

import _assets
import _browser_pool

import pytest
from jinja2 import Template

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
TS = "2026-10-26T13:06:30+00:00"
STATUS = {"heading": "aedelgard", "model": "claude-x", "model_source": "measured",
          "context_tokens": 63525, "context_window": 1000000}
MODEL = {"provider": "anthropic", "current": "claude-x",
         "models": [{"id": "claude-x", "label": "Claude X", "provider": "anthropic"}], "catalogue": {}}
DRONE = {"selected": {"id": "flash", "model": "drone-flash"}, "running": 0,
         "waiting": 0, "qualified": True, "keyed": True}
LEVEL = {"level": "medium", "budget": 4096, "levels": ["off", "low", "medium"],
         "source": "unknown"}


def history():
    long_word = "x" * 400
    return [
        {"role": "user", "origin": "user", "text": "How is the garden today?", "ts": TS,
         "id": "j1"},
        {"role": "assistant", "origin": "mind", "text": "The roses are open. " + long_word,
         "ts": TS, "id": "j2", "turn": "t-1", "display_body": "The roses are open. " + long_word,
         "status": STATUS},
        {"role": "user", "origin": "system", "text": "[SYSTEM:WAKE:TEST] resume", "ts": TS,
         "id": "j3"},
        {"role": "assistant", "origin": "mind", "text": "Resumed.", "ts": TS, "id": "j4",
         "turn": "t-2", "display_body": "Resumed.", "status": STATUS},
    ]


def run(fn, model=MODEL, model_status=200, hist=None, counts=None, mac=False, drone=None,
        tide=None, approvals=None):
    html = Template((ROOT / "tower/templates/chat.html").read_text()).render(
        body_version="t", shell_version="")
    errors = []
    hist = history() if hist is None else hist

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            # a real local asset: the bytes that ship, or an honest 404 —
            # one source of truth for every browser suite (I-031, I-032).
            return
        if path == "/":
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/model":
            if model_status != 200:
                return r.fulfill(status=model_status, content_type="application/json", body="{}")
            payload = model
        elif path == "/api/history":
            payload = {"history": hist}
        elif path == "/api/drone":
            payload = DRONE if drone is None else drone
        elif path == "/api/drone/tide":
            payload = tide if tide is not None else {"at_work": 0, "stalled": 0, "groups": []}
        elif path == "/api/thinking/level":
            payload = LEVEL
        elif path == "/api/thinking":
            payload = {"on": True}
        elif path == "/api/cascade/summary":
            payload = {"counts": counts if counts is not None else {"t-1": 3}}
        elif path == "/api/chat/active":
            payload = {"alive": False}
        elif path == "/api/approvals":
            # An optional waiting gate (default: none). Additive kwarg — every
            # existing caller is unchanged (I-031 fixture, kept conservative).
            payload = {"pending": approvals or [], "closed": []}
        else:
            payload = {}
        return r.fulfill(content_type="application/json", body=json.dumps(payload))

    with _browser_pool.open_browser_page(
        args=("--no-sandbox",),
        viewport={"width": 1280, "height": 900},
        timezone_id="Europe/Stockholm",
    ) as page:
        page.on("pageerror", lambda e: errors.append(str(e)))
        init = ('window.streams=[];window.EventSource=class{constructor(u){this.url=u;'
                'this.readyState=1;streams.push(this);}close(){this.readyState=2;}};'
                'EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;')
        if mac:
            init += "Object.defineProperty(navigator,'platform',{get:()=>'MacIntel'});"
        page.add_init_script(init)
        page.route("**/*", route)
        page.goto("http://body.test/")
        page.wait_for_timeout(900)
        return fn(page), errors


def box(page, sel):
    b = page.locator(sel).first.bounding_box()
    assert b, f"{sel} is not rendered"
    return b


def style(page, sel, *props):
    return page.evaluate(
        """([s, ps]) => { const e = document.querySelector(s); if (!e) return null;
             const c = getComputedStyle(e); return ps.map(p => c.getPropertyValue(p)); }""",
        [sel, list(props)])


def px(v):
    m = re.match(r"(-?[\d.]+)px", v or "")
    return float(m.group(1)) if m else 0.0


def rgba(v):
    nums = [float(x) for x in re.findall(r"[\d.]+", v or "")]
    if len(nums) == 3:
        nums.append(1.0)
    return nums
