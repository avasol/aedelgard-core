"""Browser-pool reuse & context isolation tests (docs/SPEC_edit_file_and_fast_gate.md §2.3)."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")


def test_browser_pool_reuses_process_with_isolated_contexts():
    import _browser_pool

    with _browser_pool.open_browser_page() as page1:
        b1 = page1.context.browser
        page1.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<h1>one</h1>"))
        page1.goto("http://pool.test/")
        page1.evaluate("localStorage.setItem('leak', 'from-page-1')")
        assert page1.evaluate("localStorage.getItem('leak')") == "from-page-1"

    with _browser_pool.open_browser_page() as page2:
        b2 = page2.context.browser
        page2.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<h1>two</h1>"))
        page2.goto("http://pool.test/")
        assert page2.evaluate("localStorage.getItem('leak')") is None

    assert b1 is b2
