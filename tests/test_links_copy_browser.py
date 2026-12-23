"""docs/SPEC_convoy3.md S3 — links look like links; a selection can be copied.
Runs the real Tower chat template in chromium."""
import json
from pathlib import Path

import pytest
from jinja2 import Template

import _assets


sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
REPLY = ("See https://aedelgard.com/download. Also [the docs](https://aedelgard.com/docs) "
         "and `https://in.code/x` and `curl https://cmd.example/z` and (https://paren.example/a).\n\n"
         "```\nhttps://fenced.example/y\n```\n\nPlain words to select here.")


def _page_run(history, after):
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
            {"alive": False} if path == "/api/chat/active" else {})
        return r.fulfill(content_type="application/json", body=json.dumps(payload))

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        except Exception as e:
            pytest.fail(f"chromium is required for these tests: {e}")
        try:
            page = browser.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script('''window.copied=[];
              Object.defineProperty(navigator,'clipboard',{value:{writeText:(t)=>{copied.push(t);return Promise.resolve();}}});
              // the browser's own copy of the selection (works on plain-HTTP LAN pages too)
              document.addEventListener('copy',()=>copied.push(String(getSelection())));
              window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){this.readyState=2;}};''')
            page.route("**/*", route)
            page.goto("http://body.test/")
            page.wait_for_timeout(400)
            return after(page), errors
        finally:
            browser.close()


def _links(page):
    return page.evaluate("""Array.from(document.querySelectorAll('#thread a')).map(a=>({
        href:a.getAttribute('href'), text:a.textContent, target:a.getAttribute('target'),
        rel:a.getAttribute('rel')||'', inCode:!!a.closest('code,pre')}))""")


def test_bare_urls_become_links_and_code_stays_text():
    links, errors = _page_run([{"role": "assistant", "text": REPLY}], _links)
    assert errors == []
    hrefs = [l["href"] for l in links]
    assert "https://aedelgard.com/download" in hrefs          # trailing '.' excluded
    assert "https://aedelgard.com/docs" in hrefs              # markdown link kept
    assert "https://in.code/x" in hrefs                       # pure-URL inline code is linked
    assert "https://paren.example/a" in hrefs                 # trailing ')' excluded
    assert not any("cmd.example" in h or "fenced.example" in h for h in hrefs)
    assert hrefs.count("https://aedelgard.com/docs") == 1     # never a link in a link
    for l in links:
        assert l["target"] == "_blank"
        assert "noopener" in l["rel"] and "noreferrer" in l["rel"]
        assert not l["inCode"]


def test_links_are_underlined():
    def after(page):
        return page.evaluate("""(()=>{const a=document.querySelector('#thread a');
            return a ? getComputedStyle(a).textDecorationLine : null})()""")
    deco, errors = _page_run([{"role": "assistant", "text": REPLY}], after)
    assert errors == []
    assert deco and "underline" in deco


def test_link_styles_have_hover_and_focus():
    css = (ROOT / "tower/templates/chat.html").read_text(encoding="utf-8")
    assert "a:hover" in css and "a:focus-visible" in css


def _select_words(page):
    page.evaluate("""(()=>{const ps=[...document.querySelectorAll('#thread p')];
        const p=ps.find(x=>x.textContent.includes('Plain words'));
        const r=document.createRange(); r.selectNodeContents(p);
        const s=getSelection(); s.removeAllRanges(); s.addRange(r);
        document.dispatchEvent(new Event('selectionchange'));
        p.dispatchEvent(new MouseEvent('mouseup',{bubbles:true}));})()""")
    page.wait_for_timeout(250)


def _visible(page):
    return page.evaluate("""(()=>{const b=document.getElementById('copySel');
        if(!b) return null; const cs=getComputedStyle(b);
        return cs.display!=='none' && cs.visibility!=='hidden' && b.offsetWidth>0})()""")


def test_selection_shows_copy_and_click_copies():
    def after(page):
        before = _visible(page)
        _select_words(page)
        shown = _visible(page)
        label = page.evaluate("document.getElementById('copySel').getAttribute('aria-label')")
        position = page.evaluate("getComputedStyle(document.getElementById('copySel')).position")
        page.click("#copySel")
        page.wait_for_timeout(100)
        return before, shown, label, position, page.evaluate("copied")
    (before, shown, label, position, copied), errors = _page_run(
        [{"role": "assistant", "text": REPLY}], after)
    assert errors == []
    assert not before
    assert shown is True
    assert label == "Copy selection"
    assert position in ("absolute", "fixed")
    assert copied and "Plain words to select here." in copied[0]


def test_collapsed_selection_hides_copy():
    def after(page):
        _select_words(page)
        page.evaluate("getSelection().removeAllRanges();document.dispatchEvent(new Event('selectionchange'))")
        page.wait_for_timeout(250)
        return _visible(page)
    shown, errors = _page_run([{"role": "assistant", "text": REPLY}], after)
    assert errors == []
    assert not shown


ATTACK = ('Bare https://a.example/"onmouseover="window.pwned=1"x and '
          "single https://b.example/'onclick='window.pwned=2' and "
          '[md](https://c.example/"onfocus="window.pwned=3") end.')


def test_a_quote_in_a_url_never_breaks_out_of_href():
    """S3-SAFE: esc() leaves quotes alone, so a URL must stop at a quote (or
    quotes must be escaped) — a link never grows extra attributes."""
    def after(page):
        return page.evaluate("""Array.from(document.querySelectorAll('#thread a')).map(a=>
            Array.from(a.attributes).map(x=>x.name).sort().join(','))""")
    attrs, errors = _page_run([{"role": "assistant", "text": ATTACK}], after)
    assert errors == []
    for names in attrs:
        assert set(names.split(",")) <= {"href", "target", "rel"}, names
    assert attrs, "the safe prefix of each URL is still linked"
