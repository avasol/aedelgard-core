"""Process-local Playwright Chromium pool for browser tests.

Launches at most one headless Chromium process per launch-args tuple per pytest
worker process and hands each test a fresh Page inside an isolated
BrowserContext (isolated cookies, storage, viewport, timezone, routes).
"""
from __future__ import annotations

import atexit
from contextlib import contextmanager

import pytest

_PW = None
_BROWSERS: dict[tuple[str, ...], object] = {}


def _shutdown() -> None:
    global _PW
    for browser in list(_BROWSERS.values()):
        try:
            browser.close()
        except Exception:
            pass
    _BROWSERS.clear()
    if _PW is not None:
        try:
            _PW.stop()
        except Exception:
            pass
        _PW = None


atexit.register(_shutdown)


def is_active() -> bool:
    return _PW is not None


def shutdown() -> None:
    _shutdown()


def _launch_fresh(key: tuple[str, ...]):
    global _PW
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    if _PW is None:
        _PW = sync_playwright().start()
    try:
        browser = _PW.chromium.launch(headless=True, args=list(key))
    except Exception:
        # Driver pipe or loop died — reset Playwright cleanly and retry once.
        _shutdown()
        _PW = sync_playwright().start()
        try:
            browser = _PW.chromium.launch(headless=True, args=list(key))
        except Exception:
            _shutdown()
            raise
    _BROWSERS[key] = browser
    return browser


def _get_browser(args: tuple[str, ...]):
    key = tuple(args)
    browser = _BROWSERS.get(key)
    if browser is not None:
        try:
            if browser.is_connected():
                return browser
        except Exception:
            pass
        try:
            browser.close()
        except Exception:
            pass
        _BROWSERS.pop(key, None)
    return _launch_fresh(key)


@contextmanager
def open_browser_page(*, args: tuple[str, ...] = ("--no-sandbox",), **context_kwargs):
    """Yield a fresh Playwright Page in an isolated BrowserContext."""
    vp = context_kwargs.get("viewport")
    if isinstance(vp, (tuple, list)) and len(vp) == 2:
        context_kwargs["viewport"] = {"width": int(vp[0]), "height": int(vp[1])}
    key = tuple(args)
    browser = _get_browser(key)
    try:
        ctx = browser.new_context(**context_kwargs)
        page = ctx.new_page()
    except Exception:
        # Pooled browser died between is_connected() and new_context() — reset and retry once.
        _shutdown()
        browser = _launch_fresh(key)
        ctx = browser.new_context(**context_kwargs)
        page = ctx.new_page()
    try:
        yield page
    finally:
        try:
            ctx.close()
        except Exception:
            pass
