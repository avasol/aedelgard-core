"""D2 — the strip test must not lean on a fixed 500 ms wall-clock wait.

Named by the 1.28.52-mind boot verification (2026-11-02 17:58); refused a release
on 2026-11-01 (tests/test_ui3_strip_browser.py::test_live_final_gets_the_strip_and_no_header).

Measured defect, against a real HTTP server whose /api/history is delayed:
    delay=   0ms -> strip rendered
    delay= 500ms -> strip rendered
    delay= 600ms -> None   <- REPRODUCED
And the page's own ready time on an idle box: 254-301 ms over 6 runs — a ~2x margin.

This file exercises the SHIPPED helper (tests/test_ui3_strip_browser._await_boot), not a
private copy, so it proves something about production. Spec:
docs/SPEC_mcp_reap_and_strip_load.md §2.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests.test_ui3_strip_browser import STATUS, _await_boot

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
# Comfortably beyond the 500 ms the harness used to guess with.
DELAY_S = 1.2


def _item(text="the answer", turn="t-1", status=STATUS, body=None):
    it = {"role": "assistant", "origin": "mind", "text": text,
          "ts": "2026-10-26T13:06:30+00:00", "id": "j" + turn, "turn": turn,
          "display_text": "**aedelgard** · header\n\n" + text,
          "display_body": body if body is not None else text}
    if status is not None:
        it["status"] = status
    return it


class _SlowApi:
    """A real HTTP server whose /api/history is slow — the machine being busy.

    Deliberately NOT a Playwright route handler: a time.sleep there stalls
    Playwright's own dispatch, which is how a first probe of this defect produced a
    FALSE NEGATIVE (the delay was absorbed and the test appeared to pass at 700 ms).
    """

    def __init__(self, delay):
        import jinja2
        self.html = jinja2.Template(
            (ROOT / "tower/templates/chat.html").read_text()).render(
            body_version="t", shell_version="")
        self.delay = delay
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                p = self.path.split("?")[0]
                if p == "/":
                    body, ct = outer.html.encode(), "text/html"
                elif p == "/api/history":
                    time.sleep(outer.delay)
                    body = json.dumps({"history": [_item()]}).encode()
                    ct = "application/json"
                else:
                    body, ct = json.dumps({"alive": False}).encode(), "application/json"
                self.send_response(200)
                self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass        # the browser gave up early — that IS the defect

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.srv.server_address[1]}/"

    def stop(self):
        self.srv.shutdown()


def test_shipped_helper_survives_a_slow_back_end():
    """`_await_boot` must reach the strip even when /api/history is slow.

    RED against the fixed-wait helper this replaced (the page has not rendered when the
    500 ms budget expires); GREEN against the condition wait.
    """
    api = _SlowApi(DELAY_S)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            try:
                page = browser.new_context(viewport={"width": 1280, "height": 900},
                                           timezone_id="Europe/Stockholm").new_page()
                page.goto(api.url)
                _await_boot(page, expect_rows=True)     # the SHIPPED helper
                segs = page.evaluate(
                    "Array.from(document.querySelectorAll("
                    "'#thread .msg.assistant .turn-strip .ts-seg'))"
                    ".map(x=>x.textContent.trim())")
                assert segs == ["aedelgard", "claude-x",
                                "Ctx 63,525 / 1,000,000 \u00b7 6.4%"]
            finally:
                browser.close()
    finally:
        api.stop()


def test_fixed_wait_loses_this_race():
    """Standing evidence the delay is beyond a fixed 500 ms guess.

    Not the shipped assertion — the proof that a wall-clock wait cannot carry this test,
    so the condition wait above is load-bearing rather than decoration. If this ever
    starts failing, the premise has changed and must be re-measured, not deleted.
    """
    api = _SlowApi(DELAY_S)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            try:
                page = browser.new_context().new_page()
                page.goto(api.url)
                page.wait_for_timeout(500)      # the old guess
                arrived = page.evaluate(
                    "!!document.querySelector('#thread .msg.assistant .turn-strip')")
                assert arrived is False, (
                    "a fixed 500 ms wait was enough after all — this spec's premise "
                    "(a ~2x margin) is wrong and must be re-measured")
            finally:
                browser.close()
    finally:
        api.stop()
