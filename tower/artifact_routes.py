"""SAFE ARTIFACT SERVING — one read-only window onto the generated files.

    GET /api/artifact?path=<relpath>[&download=1]
        the bytes of one local artifact, never anything else

The Tower writes pictures, Markdown notes, HTML reports and SVG diagrams as it
works, and chat wants to link to them. A link into the Body's own filesystem is
a hole unless it is cut exactly, so this window opens onto three folders only:

    memory/media/outbox/   what the Body made for a person to look at
    memory/reports/        the reports it wrote
    notarized/             the sealed vault (Obsidian Markdown, briefs, exports)

Everything else — the `config/` tree, `.env`, the sealed keyring, the rest of
`memory/` — is 403, whether asked for directly or by walking up with `..`. The
requested path is resolved through `Path.resolve()`, so a symlink pointing out
of an allowed folder resolves out of it and is refused too. Nothing here
writes: this is a reader, and the only state it touches is a 300-second private
cache hint.

Pages and pictures are hostile until proven otherwise, so HTML and SVG leave
with `Content-Security-Policy: sandbox`, which drops a served document into an
opaque origin with no scripts, no forms and no access to this page.

``tower/app.py`` is at its line ceiling, so the route lives here and
``tower/next_ui.py`` registers it beside the economy routes.
"""
from __future__ import annotations

import mimetypes
from pathlib import Path

from flask import jsonify, request, send_file

# The only folders whose contents may leave by this door. A prefix keeps its
# trailing slash so `memory/media/outbox2/...` is not mistaken for `outbox`.
ALLOWED_ARTIFACT_PREFIXES = (
    "memory/media/outbox/",
    "memory/reports/",
    "notarized/",
)

# Types that can execute in a browsing context; they are served sandboxed.
_SANDBOX_CSP = {"text/html", "image/svg+xml"}
_MIME_BY_SUFFIX = {
    ".html": "text/html",
    ".htm": "text/html",
    ".svg": "image/svg+xml",
    ".md": "text/markdown",
}

# Belt and braces: even inside an allowed folder these names never leave.
_DENIED_NAMES = frozenset({".env", "local-keyring.enc"})
_DENIED_PARTS = frozenset({"config"})

_FALSY = frozenset({"", "0", "false", "no", "off", "none", "null"})

_CACHE_CONTROL = "private, max-age=300"


def _bad_request(message: str):
    return jsonify({"ok": False, "error": message}), 400


def _forbidden(message: str):
    return jsonify({"ok": False, "error": message}), 403


def _refusal(rel: str) -> str:
    """Why `rel` cannot even be considered, or "" when the shape is acceptable."""
    if not rel:
        return "path is required"
    if rel.startswith("/"):
        return "path must be relative"
    if "\\" in rel:
        return "path must use forward slashes"
    if "\x00" in rel:
        return "path contains a null byte"
    if ".." in rel:
        return "path must not walk upwards"
    return ""


def _allowed_base(root: Path, rel: str) -> Path | None:
    """The allowed folder `rel` claims to live in, or None when it claims nothing."""
    for prefix in ALLOWED_ARTIFACT_PREFIXES:
        if rel.startswith(prefix):
            return root / prefix.rstrip("/")
    return None


def _denied_name(path: Path) -> bool:
    """True for the files and folders a link must never reach."""
    if path.name in _DENIED_NAMES:
        return True
    return any(part in _DENIED_PARTS for part in path.parts)


def _inside(target: Path, base: Path) -> bool:
    """True only when `target` is strictly below `base` (both already resolved)."""
    if target == base:
        return False
    return base in target.parents


def _mimetype(path: Path) -> str:
    """The type these bytes leave as; unknown endings are an opaque download."""
    known = _MIME_BY_SUFFIX.get(path.suffix.lower())
    if known:
        return known
    guessed, _encoding = mimetypes.guess_type(path.name, strict=False)
    return guessed or "application/octet-stream"


def _wants_download() -> bool:
    """True when `?download=` asks for a file rather than a view."""
    raw = request.args.get("download")
    if raw is None:
        return False
    return raw.strip().lower() not in _FALSY


def _serve(path: Path):
    """Hand over one already-validated file with its safe headers."""
    mimetype = _mimetype(path)
    resp = send_file(str(path), mimetype=mimetype, conditional=True)
    resp.headers["Cache-Control"] = _CACHE_CONTROL
    resp.headers["X-Content-Type-Options"] = "nosniff"
    if mimetype in _SANDBOX_CSP:
        resp.headers["Content-Security-Policy"] = "sandbox"
    if _wants_download():
        resp.headers["Content-Disposition"] = (
            f'attachment; filename="{path.name}"'
        )
    return resp


def register_artifact_routes(app, data_root_path) -> None:
    """Register the read-only artifact window exactly once, from register_next_ui."""
    root = Path(data_root_path).resolve()

    @app.get("/api/artifact")
    def artifact_get():
        """ONE ARTIFACT from the allowed folders, by relative path."""
        rel = request.args.get("path") or ""
        reason = _refusal(rel)
        if reason:
            return _bad_request(reason)

        base = _allowed_base(root, rel)
        if base is None:
            return _forbidden("path is outside the artifact folders")

        base_resolved = base.resolve()
        target = (root / rel).resolve()
        # resolve() has followed every symlink, so an escaping link lands here.
        if not _inside(target, base_resolved):
            return _forbidden("path is outside the artifact folders")
        if _denied_name(target.relative_to(base_resolved)):
            return _forbidden("that file is never served")

        if not target.is_file():
            return jsonify({"ok": False, "error": "no such artifact"}), 404

        return _serve(target)
