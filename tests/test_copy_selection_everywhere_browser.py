"""Selecting words on ANY Tower page offers "Copy" (aedelgard-nav.js), and it
copies exactly the selection even where navigator.clipboard is absent, as on a
plain-HTTP LAN address."""
import json
from pathlib import Path

import pytest

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

PAGE = """<!DOCTYPE html><html><body><h1>Keys</h1>
<p id="p">Some words on a page that is not the chat.</p><textarea id="t">typed</textarea>
<p id="k">Your key: <code data-secret>aedk_secretvalue</code> keep it safe.</p>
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


def _select(page, js_range):
    page.evaluate("(()=>{const r=document.createRange();" + js_range +
                  "const s=getSelection(); s.removeAllRanges(); s.addRange(r);"
                  "document.dispatchEvent(new Event('selectionchange'));})()")
    page.wait_for_timeout(150)


def test_a_secret_is_never_offered_by_the_selection_copy():
    def fn(page):
        _select(page, "r.selectNodeContents(document.querySelector('[data-secret]'));")
        inside = _shown(page)
        _select(page, "r.selectNodeContents(document.getElementById('k'));")  # drag across it
        across = _shown(page)
        _select(page, "const t=document.getElementById('k').firstChild; r.setStart(t,0); r.setEnd(t,8);")
        beside = _shown(page)
        return inside, across, beside
    (inside, across, beside), errors = _run(fn)
    assert errors == []
    assert inside is False and across is False
    assert beside is True  # ordinary words on the same line still copy


def test_key_and_setup_pages_offer_the_selection_copy():
    templates = Path(__file__).resolve().parents[1] / "tower" / "templates"
    for name in ("key.html", "setup.html"):
        assert '<script src="/static/copy-selection.js"></script>' in (templates / name).read_text(encoding="utf-8"), name
