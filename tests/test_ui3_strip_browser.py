"""U3.4–U3.6 (docs/SPEC_convoy5.md) in a real Tower page: the inline action strip."""
import json
import time
from pathlib import Path

import pytest
from jinja2 import Template

import _assets


sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
TS = "2026-10-26T13:06:30+00:00"
STATUS = {"heading": "aedelgard", "model": "claude-x", "model_source": "measured",
          "context_tokens": 63525, "context_window": 1000000}
STEPS = [{"tool": "run_shell", "in": "ls -la", "out": "total 0", "ms": 120, "ok": True},
         {"tool": "read_file", "in": "/x", "out": "Error: nope", "ms": 1500, "ok": False}]


def _await_boot(page, expect_rows):
    """Wait on the CONDITION this page actually needs — never a wall-clock guess.

    A fixed ``wait_for_timeout(500)`` held only a ~2x margin over the page's own
    254-301 ms ready time (measured 2026-11-02), and loses outright against a slow
    /api/history (returns None at 600 ms). The marker below is the page's own boot
    signal: ``window._aeLocal`` is assigned at the very end of chat.html's IIFE, after
    ``loadCascadeCounts().then(loadHistory(true))`` has been issued.
    """
    page.wait_for_function("() => !!window._aeLocal", timeout=30000)
    if expect_rows:
        page.wait_for_selector("#thread .msg.assistant", timeout=30000)


def _run(history, fn, counts=None, state=None, delay_s=0.0):
    html = Template((ROOT / "tower/templates/chat.html").read_text()).render(
        body_version="t", shell_version="")
    errors, cascade_calls = [], []

    def route(r):
        url = r.request.url
        path = url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if delay_s:
            time.sleep(delay_s)      # the machine being busy
        if path == "/":
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/history":
            payload = {"history": history}
        elif path == "/api/chat/active":
            payload = state or {"alive": False}
        elif path == "/api/cascade/summary":
            payload = {"counts": counts or {}}
        elif path == "/api/cascade":
            cascade_calls.append(url)
            payload = {"turn": "t", "steps": STEPS}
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
            page.add_init_script('''window.streams=[];window.EventSource=class{constructor(u){this.url=u;this.readyState=1;streams.push(this);}
              close(){this.readyState=2;}};EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route("**/*", route)
            page.goto("http://body.test/")
            _await_boot(page, expect_rows=bool(history))
            return fn(page), errors, cascade_calls
        finally:
            browser.close()


def _item(text="the answer", turn="t-1", status=STATUS, body=None):
    it = {"role": "assistant", "origin": "mind", "text": text, "ts": TS, "id": "j" + turn,
          "turn": turn, "display_text": "🧭 **aedelgard** · header\n\n" + text,
          "display_body": body if body is not None else text}
    if status is not None:
        it["status"] = status
    return it


STRIP_JS = """Array.from(document.querySelectorAll('#thread .msg.assistant')).map(m=>{
  const s=m.querySelector('.turn-strip');
  return {strip: s ? Array.from(s.querySelectorAll('.ts-seg')).map(x=>x.textContent.trim()) : null,
          btn: !!(s && s.querySelector('button.ts-details')),
          text: s ? s.textContent : '',
          oldCascade: !!m.querySelector('details.cascade'),
          body: (m.querySelector('.body')||m).innerText};})"""


def test_full_strip_in_order():
    rows, errors, _ = _run([_item()], lambda p: p.evaluate(STRIP_JS), counts={"t-1": 3})
    assert errors == []
    r = rows[0]
    assert r["strip"] == ["🛠 3 actions", "aedelgard", "claude-x",
                          "Ctx 63,525 / 1,000,000 · 6.4%"]
    assert r["btn"] is True
    assert "View details" in r["text"]
    assert r["oldCascade"] is False


def test_body_comes_from_display_body_not_the_header():
    rows, _, _ = _run([_item()], lambda p: p.evaluate(STRIP_JS), counts={"t-1": 1})
    assert "🧭" not in rows[0]["body"]
    assert "the answer" in rows[0]["body"]
    assert rows[0]["strip"][0] == "🛠 1 action"


def test_status_only_strip_has_no_actions_and_no_button():
    rows, _, _ = _run([_item()], lambda p: p.evaluate(STRIP_JS))
    assert rows[0]["strip"] == ["aedelgard", "claude-x", "Ctx 63,525 / 1,000,000 · 6.4%"]
    assert rows[0]["btn"] is False


def test_unknown_window_shows_tokens_only():
    st = dict(STATUS, context_window=None)
    rows, _, _ = _run([_item(status=st)], lambda p: p.evaluate(STRIP_JS))
    assert rows[0]["strip"][-1] == "Ctx 63,525"


def test_nothing_known_renders_no_strip_and_no_dash():
    rows, errors, _ = _run([_item(status=None)], lambda p: p.evaluate(STRIP_JS))
    assert errors == []
    assert rows[0]["strip"] is None
    html, _, _ = _run([_item(status=None)],
                      lambda p: p.evaluate("document.getElementById('thread').innerHTML"))
    assert "turn-strip" not in html


def test_unknown_parts_are_omitted_never_dashed():
    st = {"heading": "—", "model": None, "context_tokens": None, "context_window": None}
    rows, _, _ = _run([_item(status=st)], lambda p: p.evaluate(STRIP_JS), counts={"t-1": 2})
    assert rows[0]["strip"] == ["🛠 2 actions"]
    assert "—" not in rows[0]["text"]


def test_view_details_lazily_lists_steps():
    def fn(page):
        page.wait_for_selector("button.ts-details", timeout=30000)
        btn = page.locator("button.ts-details").first
        before = page.evaluate("document.querySelectorAll('.turn-details details.step').length")
        btn.click()
        page.wait_for_function(
            "() => document.querySelectorAll('.turn-details details.step').length === 2",
            timeout=30000,
        )
        after = page.evaluate("""(()=>{const d=document.querySelector('.turn-details');
          return {n:d.querySelectorAll('details.step').length,
                  ms:Array.from(d.querySelectorAll('details.step summary')).map(s=>s.getAttribute('data-ms')),
                  exp:document.querySelector('button.ts-details').getAttribute('aria-expanded')};})()""")
        btn.click()
        page.wait_for_function(
            "() => document.querySelector('button.ts-details').getAttribute('aria-expanded') === 'false'",
            timeout=30000,
        )
        closed = page.evaluate("""(()=>{const d=document.querySelector('.turn-details');
          return {exp:document.querySelector('button.ts-details').getAttribute('aria-expanded'),
                  shown: !!(d && d.offsetParent)};})()""")
        return before, after, closed

    (before, after, closed), errors, calls = _run([_item()], fn, counts={"t-1": 2})
    assert errors == []
    assert before == 0
    assert after["n"] == 2 and after["exp"] == "true"
    assert after["ms"][0].endswith("✓") and after["ms"][1].endswith("✗")
    assert closed["exp"] == "false" and closed["shown"] is False
    assert len(calls) == 1 and "turn=t-1" in calls[0]


def test_strip_sits_before_pills():
    item = _item(text="pick one\n[[options: A | B]]", body="pick one\n[[options: A | B]]")
    order = _run([item], lambda p: p.evaluate("""(()=>{const m=document.querySelector('#thread .msg.assistant');
      const all=Array.from(m.querySelectorAll('.turn-strip, .pills'));
      return all.map(e=>e.className.split(' ')[0]);})()"""), counts={"t-1": 1})[0]
    assert order == ["turn-strip", "pills"]


def test_strip_text_is_never_html():
    st = dict(STATUS, heading='<img src=x onerror="window.pwned=1">')
    pwned, errors, _ = _run([_item(status=st)], lambda p: p.evaluate("!!window.pwned"))
    assert pwned is False


def test_live_final_gets_the_strip_and_no_header():
    """The reconnect stream's done event (U3.3) paints the same strip."""
    state = {"alive": False}

    def fn(page):
        state.update(alive=True, turn_id="live-a")
        page.evaluate("window.dispatchEvent(new Event('online'))")
        page.wait_for_function(
            "streams.filter(s=>s.url.includes('/api/chat/events')).length===1")
        ev = {"type": "done", "text": "live reply",
              "display_text": "\U0001f9ed **aedelgard** \u00b7 header\n\nlive reply",
              "display_body": "live reply", "status": STATUS, "status_known": True,
              "actions": 2}
        payload = json.dumps(json.dumps(ev))
        page.evaluate("streams.find(s=>s.url.includes('/api/chat/events'))"
                      ".onmessage({data:" + payload + "})")
        page.wait_for_selector("#thread .msg.assistant .turn-strip", timeout=30000)
        return page.evaluate(STRIP_JS)

    rows, errors, _ = _run([], fn, state=state)
    assert errors == []
    live = rows[-1]
    assert "live reply" in live["body"] and "\U0001f9ed" not in live["body"]
    assert live["strip"] == ["\U0001f6e0 2 actions", "aedelgard", "claude-x",
                             "Ctx 63,525 / 1,000,000 \u00b7 6.4%"]
    assert live["btn"] is True
