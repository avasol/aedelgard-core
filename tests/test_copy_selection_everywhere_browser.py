"""Selecting words on ANY Tower page offers "Copy" (aedelgard-nav.js), and it
copies exactly the selection even where navigator.clipboard is absent, as on a
plain-HTTP LAN address."""
import json

import pytest

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

PAGE = """<!DOCTYPE html><html><body><h1>Keys</h1>
<p id="p">Some words on a page that is not the chat.</p><textarea id="t">typed</textarea>
<script src="/static/aedelgard-nav.js"></script></body></html>"""


def _run(fn):
    errors = []

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path == "/":
            return r.fulfill(content_type="text/html", body=PAGE)
        return r.fulfill(content_type="application/json", body=json.dumps({}))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script("""window.copied=[];
              Object.defineProperty(navigator,'clipboard',{value:undefined});
              document.addEventListener('copy',()=>copied.push(String(getSelection())));""")
            page.route("**/*", route)
            page.goto("http://body.test/")
            page.wait_for_timeout(300)
            return fn(page), errors
        finally:
            browser.close()


def _shown(page):
    return page.evaluate("(()=>{const b=document.getElementById('copySel');"
                         "return !!b && getComputedStyle(b).display!=='none';})()")


def test_any_page_offers_copy_for_the_exact_selection():
    def fn(page):
        page.evaluate("""(()=>{const t=document.getElementById('p').firstChild;
            const r=document.createRange(); r.setStart(t,5); r.setEnd(t,19);
            const s=getSelection(); s.removeAllRanges(); s.addRange(r);
            document.dispatchEvent(new Event('selectionchange'));})()""")
        page.wait_for_timeout(150)
        shown = _shown(page)
        page.click("#copySel")
        page.wait_for_timeout(100)
        return shown, page.evaluate("copied"), page.text_content("#copySel")
    (shown, copied, label), errors = _run(fn)
    assert errors == []
    assert shown is True
    assert copied == ["words on a pag"]
    assert label == "Copied"


def test_text_fields_keep_their_own_copy():
    def fn(page):
        page.focus("#t")
        page.evaluate("document.getElementById('t').select();document.dispatchEvent(new Event('selectionchange'))")
        page.wait_for_timeout(150)
        return _shown(page)
    shown, errors = _run(fn)
    assert errors == []
    assert shown is False
