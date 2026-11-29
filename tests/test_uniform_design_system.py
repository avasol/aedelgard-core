"""Acceptance tests for Job 2: tower/static/aedelgard-uniform.css and tower/static/aedelgard-nav.js."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
CSS_PATH = ROOT / "tower" / "static" / "aedelgard-uniform.css"
JS_PATH = ROOT / "tower" / "static" / "aedelgard-nav.js"


def test_uniform_css_and_nav_js_exist_and_define_shared_tokens():
    assert CSS_PATH.is_file(), "tower/static/aedelgard-uniform.css must exist"
    assert JS_PATH.is_file(), "tower/static/aedelgard-nav.js must exist"

    css = CSS_PATH.read_text(encoding="utf-8")
    for token in ("--bg", "--panel", "--ink", "--amber", "--line", "--mono", "--sans"):
        assert token in css, f"Missing design token {token} in aedelgard-uniform.css"
    # the old uniform sidebar and its command palette were retired (2026-11-20)
    for cls in (".ae-uniform-nav", ".ae-uniform-link", ".ae-cmd-palette", ".ae-skin-chip"):
        assert cls not in css, f"Retired class {cls} is back in aedelgard-uniform.css"

    js = JS_PATH.read_text(encoding="utf-8")
    assert "AedelgardUniformNav" in js


def test_a_page_wearing_the_shared_script_grows_no_nav_and_takes_the_livery_in_chromium():
    assert CSS_PATH.is_file() and JS_PATH.is_file()
    sample_html = """<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="/static/aedelgard-uniform.css">
</head>
<body>
  <main><h1>Sample Surface</h1><a href="/chat">Return to chat</a></main>
  <script src="/static/aedelgard-nav.js"></script>
</body>
</html>"""

    def route(r):
        path = _assets.path_of(r)
        if _assets.serve(r, path):
            return
        if path == "/keys":
            return r.fulfill(status=200, content_type="text/html", body=sample_html)
        return r.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True}))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/*", route)
            page.goto("http://body.test/keys")
            page.wait_for_timeout(150)

            assert page.locator("nav, #aeCmdPalette, .ae-nav-toggle").count() == 0
            page.keyboard.press("Control+K")
            assert page.locator("#aeCmdPalette").count() == 0

            # Skin application helper works
            page.evaluate("window.AedelgardUniformNav.applySkinTokens({'--bg': '#0a0f0a', '--amber': '#a8d8a8'})")
            bg = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()")
            assert bg == "#0a0f0a"
            assert errors == []
        finally:
            browser.close()
