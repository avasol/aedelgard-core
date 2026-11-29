"""U2.2–U2.6 (docs/SPEC_convoy4.md) in a real Tower page: timestamps, the ⋮ menu,
wrapping, thin scrollbar, separators. Runs the real template in chromium."""
import json
from pathlib import Path

import pytest
from jinja2 import Template

import _assets


sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
TS_USER = "2026-10-26T13:05:00+00:00"
TS_MIND = "2026-10-26T13:06:30+00:00"


def _run(history, fn, state=None):
    html = Template((ROOT / "tower/templates/chat.html").read_text()).render(
        body_version="t", shell_version="")
    errors = []

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path == "/":
            return r.fulfill(content_type="text/html", body=html)
        payload = {"history": history} if path == "/api/history" else (
            (state or {"alive": False}) if path == "/api/chat/active" else {})
        return r.fulfill(content_type="application/json", body=json.dumps(payload))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 900},
                                      timezone_id="Europe/Stockholm")
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script('''window.streams=[];window.copied=[];
              window.EventSource=class{constructor(u){this.url=u;this.readyState=1;streams.push(this);}
              close(){this.readyState=2;}};EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;
              Object.defineProperty(navigator,'clipboard',{value:{writeText:(t)=>{copied.push(t);return Promise.resolve();},
                readText:()=>Promise.resolve(copied[copied.length-1]||'')}});''')
            page.route("**/*", route)
            page.goto("http://body.test/")
            page.wait_for_timeout(400)
            return fn(page), errors
        finally:
            browser.close()


BASIC = [
    {"role": "user", "origin": "user", "text": "hello", "ts": TS_USER, "id": "j1"},
    {"role": "assistant", "origin": "mind", "text": "hi there", "ts": TS_MIND, "id": "j2",
     "turn": "turn-abc"},
]


def test_history_messages_show_local_hhmm_with_full_date_title():
    def fn(page):
        return page.evaluate("""Array.from(document.querySelectorAll('#thread .msg')).map(m=>{
            const t=m.querySelector('time.msg-ts');
            return {ts:m.dataset.ts, text:t&&t.textContent, dt:t&&t.getAttribute('datetime'),
                    title:t&&t.title};})""")
    rows, errors = _run(BASIC, fn)
    assert errors == []
    assert [r["ts"] for r in rows] == [TS_USER, TS_MIND]
    # Europe/Stockholm in late October 2026 (after DST ends 10-25) is UTC+1
    assert [r["text"] for r in rows] == ["14:05", "14:06"]
    assert rows[0]["dt"] == TS_USER
    assert rows[0]["title"] and "14:05" in rows[0]["title"]


def test_bad_timestamp_renders_no_nan():
    hist = [{"role": "user", "origin": "user", "text": "x", "ts": "not-a-date", "id": "j"}]
    text, errors = _run(hist, lambda p: p.evaluate("document.getElementById('thread').innerHTML"))
    assert errors == []
    assert "NaN" not in text


def test_live_reply_gets_current_time():
    state = {"alive": False}

    def fn(page):
        state.update(alive=True, turn_id="live-a")
        page.evaluate("window.dispatchEvent(new Event('online'))")
        page.wait_for_function(
            "streams.filter(s=>s.url.includes('/api/chat/events')).length===1")
        payload = json.dumps(json.dumps({"type": "done", "text": "live reply"}))
        page.evaluate("streams.find(s=>s.url.includes('/api/chat/events'))"
                      ".onmessage({data:" + payload + "})")
        page.wait_for_timeout(200)
        return page.evaluate("""(()=>{const ms=document.querySelectorAll('#thread .msg');
            const m=ms[ms.length-1]; const t=m&&m.querySelector('time.msg-ts');
            return {body:m&&m.innerText, t:t?t.textContent:null,
                    now:new Date().toTimeString().slice(0,5)};})()""")
    out, errors = _run(BASIC, fn, state)
    assert errors == []
    assert "live reply" in out["body"]
    assert out["t"] and len(out["t"]) == 5 and out["t"][2] == ":"


def test_more_menu_offers_copy_and_turn_id_only_where_known():
    def fn(page):
        btns = page.query_selector_all("#thread .msg button.msg-more")
        out = {"count": len(btns),
               "labels": [b.get_attribute("aria-label") for b in btns]}
        btns[0].click()
        out["user_items"] = page.evaluate(
            "Array.from(document.querySelectorAll('.msg-menu [role=menuitem]')).map(b=>b.textContent.trim())")
        btns[1].click()
        out["open_menus"] = page.evaluate("document.querySelectorAll('.msg-menu').length")
        out["mind_items"] = page.evaluate(
            "Array.from(document.querySelectorAll('.msg-menu [role=menuitem]')).map(b=>b.textContent.trim())")
        page.click("text=Copy turn id")
        out["clip"] = page.evaluate("navigator.clipboard.readText()")
        btns[1].click()
        page.keyboard.press("Escape")
        out["after_escape"] = page.evaluate("document.querySelectorAll('.msg-menu').length")
        return out
    out, errors = _run(BASIC, fn)
    assert errors == []
    assert out["count"] == 2
    assert out["labels"] == ["Message options", "Message options"]
    assert out["user_items"] == ["Copy text"]
    assert out["open_menus"] == 1
    assert out["mind_items"] == ["Copy text", "Copy turn id"]
    assert out["clip"] == "turn-abc"
    assert out["after_escape"] == 0


def test_copy_text_copies_the_message_body():
    def fn(page):
        page.query_selector_all("#thread .msg button.msg-more")[1].click()
        page.click("text=Copy text")
        return page.evaluate("navigator.clipboard.readText()")
    clip, errors = _run(BASIC, fn)
    assert errors == []
    assert clip.strip() == "hi there"


def test_long_unbroken_text_does_not_scroll_sideways():
    hist = [{"role": "assistant", "origin": "mind", "text": "x" * 600, "ts": TS_MIND, "id": "j"}]
    ok, errors = _run(hist, lambda p: p.evaluate(
        "(()=>{const s=document.getElementById('scroll');return s.scrollWidth<=s.clientWidth+1;})()"))
    assert errors == []
    assert ok


def test_thin_scrollbar_and_gentle_separators():
    css = (ROOT / "tower/templates/chat.html").read_text()
    assert "::-webkit-scrollbar" in css

    def fn(page):
        return page.evaluate("""(()=>{
          const s=getComputedStyle(document.getElementById('scroll'));
          const ms=document.querySelectorAll('#thread .msg');
          const b=getComputedStyle(ms[1]);
          return {sw:s.scrollbarWidth, bw:b.borderTopWidth, bc:b.borderTopColor};})()""")
    out, errors = _run(BASIC, fn)
    assert errors == []
    assert out["sw"] == "thin"
    assert out["bw"] == "1px"
    import re
    m = re.match(r"rgba\(\d+, \d+, \d+, ([0-9.]+)\)", out["bc"])
    assert m and float(m.group(1)) <= 0.12
