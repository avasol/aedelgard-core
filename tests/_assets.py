"""Serve the Tower's real local assets to a Playwright route handler.

THE WOUND (I-032, fixed 2026-11-05)
Sixteen of the twenty browser suites hand-roll their own catch-all route whose
last line is `payload = {}` + `content_type='application/json'`. That fallback
swallows EVERY path it does not know — including `/static/aedelgard-chat.css`
and `/static/logo-mark.svg` — so a suite that serves the real
`tower/templates/chat.html` hands the browser a page whose stylesheet is
`{}`. The browser parses ZERO rules from it and every geometry assertion in
that suite silently measures a page that does not exist.

I-031 fixed exactly this inside `tests/_fidelity.py`; this module is the cure
for the other twelve, which cannot use that fixture because they need their own
per-scenario API shapes.

THIS IS S005's CLASS, LIVING INSIDE THE TEST HARNESS
A green suite that never touches the artifact that ships is decoration. The
release gate runs all twenty suites; twelve of them were blind to the sheet.

HOW TO USE IT — call it FIRST, before any of your own branches:

    import _assets as assets

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if assets.serve(r, path):        # real bytes, or an honest 404
            return
        if path == "/":
            return r.fulfill(content_type="text/html", body=html)
        ...
        payload = {}                     # now reaches only UNKNOWN API paths
        return r.fulfill(content_type="application/json", body=json.dumps(payload))

`tests/test_no_stubbed_assets.py` fails if a suite serves the app's chat page
without routing its assets through here, so this is a ratchet, not a habit.

It imports nothing from playwright or pytest on purpose: the ratchet inspects
this module's callers statically, and a module that can `importorskip` is a
module that can silently vanish.
"""
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "tower" / "static"

CONTENT_TYPES = {
    ".css": "text/css",
    ".js": "application/javascript",
    ".mjs": "application/javascript",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".json": "application/json",
    ".txt": "text/plain",
    ".ico": "image/x-icon",
}

PREFIX = "/static/"
LOCAL_HOSTS = {"body.test", "127.0.0.1", "localhost", ""}


def path_of(route) -> str:
    """The request path, ignoring host, query and any test's fake base URL."""
    return urlsplit(route.request.url).path


def is_external(route) -> bool:
    """True when the request targets an external origin (e.g. fonts.googleapis.com)."""
    host = (urlsplit(route.request.url).hostname or "").lower()
    return host not in LOCAL_HOSTS


def is_asset_path(path: str) -> bool:
    """True if `path` addresses a locally served static asset."""
    return normalise(path).startswith(PREFIX)


def normalise(path: str) -> str:
    """Strip a query/fragment so `/static/x.css?v=2` is still an asset."""
    return (path or "").split("?")[0].split("#")[0]


def asset_response(path: str):
    """(status, content_type, body) for a static path — never a JSON stub.

    A missing file is an honest 404 with a plain-text body. A path that tries
    to climb out of the static directory is refused the same way.
    """
    rel = normalise(path)[len(PREFIX):]
    parts = [p for p in rel.split("/") if p]
    if not parts or ".." in parts:
        return 404, "text/plain", b"missing"
    target = STATIC_DIR.joinpath(*parts)
    if not target.is_file():
        return 404, "text/plain", b"missing"
    ctype = CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
    return 200, ctype, target.read_bytes()


def serve(route, path: str = "") -> bool:
    """Fulfil `route` from disk when it addresses a local asset, or stub external CDNs.

    Returns True if it handled the request (the caller must then return).
    Returns False for everything else, leaving the caller's API branches in
    charge. Pass the path you already computed, or omit it to have it parsed.
    """
    if is_external(route):
        route.fulfill(status=200, content_type="text/css", body=b"")
        return True
    p = normalise(path) if path else path_of(route)
    if not p.startswith(PREFIX):
        return False
    status, ctype, body = asset_response(p)
    route.fulfill(status=status, content_type=ctype, body=body)
    return True
