"""Acceptance tests for Win11 pywebview external link opening.

Root cause: inside a frozen Windows windowed app (pywebview / WebView2),
pywebview's OPEN_EXTERNAL_LINKS_IN_BROWSER delegates to Python's
webbrowser.open(), which silently no-ops. body_launch._open_browser_robust()
already solves this with os.startfile() first on Windows.

Contract:
1. packaging/common/body_launch.py:
   - Exports a _WebviewBridge class with open_external(self, url: str) -> bool.
   - open_external() accepts ONLY http:// and https:// URLs (rejects file://,
     javascript:, cmd:, empty strings, non-strings) and delegates valid URLs
     to _open_browser_robust(url), returning True (False when rejected).
   - webview.create_window(...) in _open_native_window() passes js_api=_WebviewBridge().
2. tower/static/aedelgard-nav.js:
   - Installs a delegated document click listener for a[href][target="_blank"]
     that intercepts clicks when window.pywebview.api.open_external is a
     function, calls open_external(a.href) for http(s) URLs, and calls
     event.preventDefault().
   - Does NOT intercept when window.pywebview.api.open_external is absent
     (normal browser tabs) or for non-http(s) hrefs.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

REPO = Path(__file__).resolve().parent.parent


def _load_body_launch():
    spec = importlib.util.spec_from_file_location(
        "body_launch_test_mod",
        REPO / "packaging/common/body_launch.py",
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class TestBodyLaunchWebviewBridge:
    def test_webview_bridge_allows_http_and_https_and_rejects_other_schemes(self):
        mod = _load_body_launch()
        assert hasattr(mod, "_WebviewBridge"), "_WebviewBridge missing from body_launch.py"
        bridge = mod._WebviewBridge()

        opened: list[str] = []
        with patch.object(mod, "_open_browser_robust", side_effect=opened.append):
            assert bridge.open_external("https://example.com/docs") is True
            assert bridge.open_external("http://127.0.0.1:8080/api/media/abc") is True
            for bad in (
                "",
                "   ",
                "javascript:alert(1)",
                "file:///C:/Windows/System32/calc.exe",
                "ms-msdt:/id",
                "ftp://example.com/file",
                "//evil.example/phish",
                None,
            ):
                assert bridge.open_external(bad) is False, f"expected False for {bad!r}"

        assert opened == [
            "https://example.com/docs",
            "http://127.0.0.1:8080/api/media/abc",
        ]

    def test_create_window_passes_js_api_webview_bridge(self):
        src = (REPO / "packaging/common/body_launch.py").read_text(encoding="utf-8")
        idx = src.index("webview.create_window(")
        call_block = src[idx:idx + 400]
        assert "js_api=_WebviewBridge()" in call_block


class TestNavExternalLinkDelegation:
    def test_delegated_click_calls_pywebview_open_external_and_falls_back_in_browser(self):
        node = shutil.which("node")
        if not node:
            pytest.skip("node not available for JS nav click test")

        nav_js = (REPO / "tower/static/aedelgard-nav.js").read_text(encoding="utf-8")
        driver = r"""
const navSrc = %s;

function runCase(withPywebview, href, target) {
  const listeners = {};
  const opened = [];
  let prevented = false;
  global.document = {
    readyState: "complete",
    documentElement: { classList: { add() {} }, style: { setProperty() {} } },
    body: { classList: { add() {}, remove() {}, contains() { return false; } }, appendChild() {} },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    getElementById() { return null; },
    createElement() { return { style: {}, setAttribute() {}, addEventListener() {} }; },
    addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
  };
  global.window = {
    self: null,
    top: null,
    location: { pathname: "/", origin: "http://127.0.0.1:8080", href: "http://127.0.0.1:8080/" },
    addEventListener() {},
  };
  global.window.self = global.window;
  global.window.top = global.window;
  if (withPywebview) {
    global.window.pywebview = { api: { open_external(u) { opened.push(u); return true; } } };
  }
  eval(navSrc);
  const anchor = {
    tagName: "A",
    href,
    target,
    getAttribute(k) { return k === "href" ? href : k === "target" ? target : null; },
    closest(sel) { return sel.includes("a") ? anchor : null; },
  };
  const ev = {
    target: anchor,
    defaultPrevented: false,
    preventDefault() { prevented = true; this.defaultPrevented = true; },
  };
  for (const fn of (listeners.click || [])) fn(ev);
  return { opened, prevented };
}

const results = {
  webview_https: runCase(true, "https://example.com/page", "_blank"),
  webview_local: runCase(true, "http://127.0.0.1:8080/api/media/abc", "_blank"),
  webview_same_tab: runCase(true, "http://127.0.0.1:8080/keys", ""),
  webview_js: runCase(true, "javascript:alert(1)", "_blank"),
  browser_https: runCase(false, "https://example.com/page", "_blank"),
};
console.log(JSON.stringify(results));
""" % json.dumps(nav_js)

        proc = subprocess.run(
            [node, "-e", driver],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        res = json.loads(proc.stdout)
        assert res["webview_https"] == {"opened": ["https://example.com/page"], "prevented": True}
        assert res["webview_local"] == {"opened": ["http://127.0.0.1:8080/api/media/abc"], "prevented": True}
        assert res["webview_same_tab"] == {"opened": [], "prevented": False}
        assert res["webview_js"] == {"opened": [], "prevented": False}
        assert res["browser_https"] == {"opened": [], "prevented": False}
