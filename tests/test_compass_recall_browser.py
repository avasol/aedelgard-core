"""A heading switch's recall turn must paint its reply exactly once (manifest D1).

The recall flow streams the reply into its own bubble, but never told the paint
ledger: the next history poll saw one more server item than it had painted and
painted the recall reply a second time. These run the real template in chromium.
"""
import json
from pathlib import Path

import pytest
from jinja2 import Template

import _assets


sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
REPLY = "Recalled: three open threads about the work corridor."


def _run(fallback=False):
    html = Template((ROOT / "tower/templates/chat.html").read_text()).render(
        body_version="t", shell_version="")
    server = {"history": []}
    errors = []

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path == "/":
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/history":
            payload = {"history": server["history"]}
        elif path == "/api/chat/send":
            payload = {"error": "no stream"} if fallback else {"turn_id": "recall-1"}
        elif path == "/api/chat":
            server["history"] = [
                {"role": "user", "text": "[COMPASS:SWITCH] primer", "turn": "recall-1"},
                {"role": "assistant", "text": REPLY, "turn": "recall-1"}]
            payload = {"response": REPLY, "display_response": REPLY}
        elif path == "/api/chat/active":
            payload = {"alive": False}
        else:
            payload = {}
        return r.fulfill(content_type="application/json", body=json.dumps(payload))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script('''window.streams=[]; window.EventSource=class {
              constructor(url){this.url=url;this.readyState=1;streams.push(this);}
              close(){this.readyState=2;}
            }; EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route("**/*", route)
            page.goto("http://body.test/")
            page.wait_for_timeout(400)
            page.evaluate("""()=>{const d=document.getElementById('compassDial');
              d.style.display='';const o=document.createElement('option');
              o.value='work';o.textContent='work';d.appendChild(o);d.value='work';
              d.dispatchEvent(new Event('change',{bubbles:true}));}""")
            if not fallback:
                page.wait_for_function(
                    "streams.filter(s=>s.url.includes('/api/chat/events')).length===1")
                server["history"] = [
                    {"role": "user", "text": "[COMPASS:SWITCH] primer", "turn": "recall-1"},
                    {"role": "assistant", "text": REPLY, "turn": "recall-1"}]
                done = json.dumps(json.dumps({"type": "done", "text": REPLY}))
                page.evaluate("streams.find(s=>s.url.includes('/api/chat/events'))"
                              ".onmessage({data:" + done + "})")
            page.wait_for_timeout(5800)   # one history poll (every 5 s) after the turn ends
            text = page.evaluate("document.getElementById('thread').innerText")
            return text, errors
        finally:
            browser.close()


def test_recall_reply_is_painted_once_after_the_history_poll():
    text, errors = _run()
    assert errors == []
    assert text.count("Recalled: three open threads") == 1


def test_recall_fallback_reply_is_painted_once_after_the_history_poll():
    text, errors = _run(fallback=True)
    assert errors == []
    assert text.count("Recalled: three open threads") == 1
