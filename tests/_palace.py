"""Shared real-Chromium harness for the palace viewer and its plug-ins
(docs/SPEC_palace_convoy.md). Real page, real static assets (tests/_assets.py),
stubbed /api/* with invented data.

    from _palace import run, state
    out, errors, calls = run(fn, plugins=["palace-time.js"], api={"/api/x": {...}})

`api` maps a path to a JSON body, or to a callable(args: dict) -> body.
`calls` is every (method, path) the page asked the body for.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from urllib.parse import unquote

import pytest
from jinja2 import Template

import _assets
import _browser_pool

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "tower" / "static"

# Two rooms in one wing; drawers dated across Jan-Apr 2026; three facts, one ended.
MAP = {
    "total": 46, "wings": [{"name": "agent", "count": 46}],
    "rooms": [{"wing": "agent", "room": "garden", "count": 40, "halls": {"projects": 30, "people": 10}},
              {"wing": "agent", "room": "letters", "count": 6, "halls": {"people": 6}}],
    "halls": [{"name": "projects", "count": 30}, {"name": "people", "count": 16}],
    "kg": {"truncated": False, "triples": [
        {"s": "mira", "p": "tends", "o": "garden", "from": "2026-01-02", "to": None},
        {"s": "oskar", "p": "built", "o": "lamp_room", "from": "2026-02-01", "to": "2026-03-15"},
        {"s": "mira", "p": "prefers", "o": "tea", "from": "2026-04-01", "to": None}]},
}
ROOM_SIZE = {"garden": 40, "letters": 6}


def drawer(room: str, i: int) -> dict:
    """Drawer `<room>-<i>`: month = 1 + i % 4 (so dates run 2026-01 .. 2026-04)."""
    a = i * 2.39996
    return {"id": f"{room}-{i}", "hall": "projects" if i % 4 else "people", "status": "active",
            "date": f"2026-{1 + i % 4:02d}-10", "source": "note.md",
            "preview": f"Note {i} of the {room}.", "superseded_by": "",
            "p": [round(math.cos(a) * .6, 3), round((i % 7 - 3) / 6, 3), round(math.sin(a) * .6, 3)]}


def located(did: str) -> dict:
    room, i = did.rsplit("-", 1)
    d = drawer(room, int(i))
    d.update({"wing": "agent", "room": room, "corridor": ""})
    del d["p"]
    return d


def detail(did: str) -> dict:
    room, i = did.rsplit("-", 1)
    other = "letters" if room == "garden" else "garden"
    d = located(did)
    d.update({"text": f"The full text of {did}.", "truncated": False, "origin": "unknown",
              "confidence": 1.0, "entities": ["Mira", "Nobody"],
              "neighbours": [dict(located(f"{room}-{(int(i) + 1) % 6}"), distance=0.11),
                             dict(located(f"{other}-2"), distance=0.37)]})
    del d["preview"]
    return d


def _builtin(path: str, args: dict):
    if path == "/api/palace/map":
        return MAP
    if path == "/api/palace/room":
        room = args.get("room", "garden")
        n = ROOM_SIZE.get(room, 0)
        return {"wing": "agent", "room": room, "count": n, "shown": n, "layout": "vectors",
                "drawers": [drawer(room, i) for i in range(n)]}
    if path == "/api/palace/drawer":
        return detail(args.get("id", "garden-0"))
    if path == "/api/palace/locate":
        return [located(i) for i in args.get("ids", "").split(",") if i]
    if path == "/api/palace/find":
        return [located("letters-3")]
    return None


def run(fn, *, viewport=(1280, 800), fragment="", plugins=(), api=None):
    """Open /palace with the given plug-ins and hand the page to `fn`."""
    for name in plugins:
        assert (STATIC / name).is_file(), f"tower/static/{name} does not exist yet"
    html = Template((ROOT / "tower/templates/palace.html").read_text(encoding="utf-8")).render(
        plugins=list(plugins))
    api = api or {}
    errors, calls = [], []

    def route(r):
        path = _assets.path_of(r)
        if _assets.serve(r, path):
            return
        q = r.request.url.split("?", 1)[1] if "?" in r.request.url else ""
        args = {k: unquote(v) for k, v in (p.split("=", 1) for p in q.split("&") if "=" in p)}
        calls.append((r.request.method, path))
        if path == "/palace":
            return r.fulfill(content_type="text/html", body=html)
        if path in api:
            body = api[path](args) if callable(api[path]) else api[path]
        else:
            body = _builtin(path, args)
        if body is None:
            return r.fulfill(status=404, content_type="application/json", body='{"error":"not found"}')
        return r.fulfill(content_type="application/json", body=json.dumps(body))

    with _browser_pool.open_browser_page(
        args=("--no-sandbox", "--enable-unsafe-swiftshader"),
        viewport={"width": viewport[0], "height": viewport[1]},
    ) as page:
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", route)
        page.goto("http://body.test/palace" + fragment)
        page.wait_for_function("window.AedelgardPalace && window.AedelgardPalace.state.rooms.length === 2")
        return fn(page), errors, calls


def state(page, expr: str):
    """Evaluate `expr` with S bound to the viewer's state and P to its public API."""
    return page.evaluate("(() => { const P = window.AedelgardPalace, S = P.state; return " + expr + "; })()")


def settle(page):
    """Wait until the viewer has rebuilt its buffers from the current state."""
    page.wait_for_function("!window.AedelgardPalace.state.dirty")
