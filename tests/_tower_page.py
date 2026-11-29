"""Open one Tower page in real Chromium with stubbed /api/* (invented data).

    from _tower_page import open_page
    out, errors, calls = open_page("drone_briefs.html", "/drone/briefs", fn,
                                   ctx={"briefs": []}, api={"/api/drone/tide": {...}})

Real template, real static assets (tests/_assets.py). `api` maps a path to a
JSON body or to a callable(args: dict[, method: str]) -> body; any other /api path answers {}.

The chat shell is the common case, so `open_page(fn, ...)` is shorthand for
`open_page("chat.html", "/", fn, ...)`.
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import unquote

import pytest
from jinja2 import Template

import _assets
import _browser_pool

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def open_page(template, url_path=None, fn=None, *, ctx=None, api=None, viewport=(1280, 800), fragment="",
              init_script=None):
    if callable(template):                     # the chat page is the common case: open_page(fn, ...)
        template, url_path, fn = "chat.html", "/", template
    if url_path is None or fn is None:
        raise TypeError("open_page(template, url_path, fn, ...)")
    html = Template((ROOT / "tower/templates" / template).read_text(encoding="utf-8")).render(**(ctx or {}))
    api = api or {}
    errors, calls = [], []

    def route(r):
        path = _assets.path_of(r)
        if _assets.serve(r, path):
            return
        q = r.request.url.split("?", 1)[1] if "?" in r.request.url else ""
        args = {k: unquote(v) for k, v in (p.split("=", 1) for p in q.split("&") if "=" in p)}
        calls.append((r.request.method, path))
        if path == url_path:
            return r.fulfill(content_type="text/html", body=html)
        body = api.get(path, {})
        if callable(body):
            # a stub may take (args) or (args, method) when a read and a write differ
            try:
                body = body(args, r.request.method)
            except TypeError:
                body = body(args)
        return r.fulfill(content_type="application/json", body=json.dumps(body))

    with _browser_pool.open_browser_page(
        args=("--no-sandbox",),
        viewport={"width": viewport[0], "height": viewport[1]},
    ) as page:
        page.on("pageerror", lambda e: errors.append(str(e)))
        if init_script:
            page.add_init_script(init_script)
        page.route("**/*", route)
        page.goto("http://body.test" + url_path + fragment)
        return fn(page), errors, calls
