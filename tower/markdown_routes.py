"""THE MARKDOWN READER'S DOOR — read one Markdown file as text, and save it back.

    GET  /api/markdown?path=<relpath>
        {"ok", "path", "name", "text", "sha", "writable", "sealed"}
    POST /api/markdown  {"path", "text", "sha"}
        writes the file after keeping a copy of what it replaces

The reader (tower/static/signal-markdown.js) opens Markdown that chat links to.
It reads through the same three folders as the artifact window
(tower/artifact_routes.py) and nothing else:

    memory/media/outbox/   readable and writable
    memory/reports/        readable and writable
    notarized/             readable only: each note is sealed with its SHA-256,
                           so an edit here would break the seal

A path may also arrive absolute when it names a file under the data root (a
model often prints the full path); it is cut back to its relative form and
judged like any other. Only `.md` and `.markdown` files are served.

A save is never silent. It must name the `sha` of the text it was edited from,
so an edit made against an older copy is refused (409) instead of overwriting
what the mind wrote meanwhile. The replaced text is kept first under
`memory/md_backups/<UTC stamp>/<relpath>`, outside every served folder, and the
new text lands by an atomic rename. Only existing files are written: this door
edits, it does not create.

State-changing requests from another website are refused by the Tower's origin
gate (tower/app.py) before they reach this module.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import time
from pathlib import Path

from flask import jsonify, request

from tower.artifact_routes import _allowed_base, _denied_name, _inside, _refusal

WRITABLE_PREFIXES = ("memory/media/outbox/", "memory/reports/")
SEALED_PREFIX = "notarized/"
BACKUP_DIR = "memory/md_backups"
MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})
MAX_BYTES = 2 * 1024 * 1024


def _fail(status: int, message: str):
    return jsonify({"ok": False, "error": message}), status


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _relative(root: Path, raw: str) -> str:
    """`raw` as a path relative to the data root; absolute paths outside it stay absolute."""
    rel = str(raw or "").strip()
    if rel.startswith("/") or (len(rel) > 2 and rel[1] == ":"):
        try:
            return Path(rel).resolve().relative_to(root).as_posix()
        except (ValueError, OSError):
            return rel
    return rel


def _locate(root: Path, raw: str):
    """(relpath, resolved file) for an allowed Markdown file, or an error response."""
    rel = _relative(root, raw)
    reason = _refusal(rel)
    if reason:
        return _fail(400, reason)
    if Path(rel).suffix.lower() not in MARKDOWN_SUFFIXES:
        return _fail(400, "only Markdown files open here")
    base = _allowed_base(root, rel)
    if base is None:
        return _fail(403, "path is outside the folders the reader may open")
    base_resolved = base.resolve()
    target = (root / rel).resolve()
    if not _inside(target, base_resolved):
        return _fail(403, "path is outside the folders the reader may open")
    if _denied_name(target.relative_to(base_resolved)):
        return _fail(403, "that file is never served")
    if not target.is_file():
        return _fail(404, "no such file")
    if target.stat().st_size > MAX_BYTES:
        return _fail(413, "file is larger than the reader opens (2 MB)")
    return rel, target


def _keep_backup(root: Path, rel: str, data: bytes) -> str:
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    dest = root / BACKUP_DIR / stamp / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return dest.relative_to(root).as_posix()


def _write_atomic(target: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".md-save-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, target)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def register_markdown_routes(app, data_root_path) -> None:
    """Register the reader's door exactly once, from register_next_ui."""
    root = Path(data_root_path).resolve()

    @app.get("/api/markdown")
    def markdown_get():
        found = _locate(root, request.args.get("path") or "")
        if not isinstance(found[0], str):
            return found
        rel, target = found
        data = target.read_bytes()
        resp = jsonify({
            "ok": True, "path": rel, "name": target.name,
            "text": data.decode("utf-8", errors="replace"), "sha": _sha(data),
            "writable": rel.startswith(WRITABLE_PREFIXES),
            "sealed": rel.startswith(SEALED_PREFIX),
        })
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.post("/api/markdown")
    def markdown_post():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
            return _fail(400, "send {path, text, sha}")
        found = _locate(root, payload.get("path") or "")
        if not isinstance(found[0], str):
            return found
        rel, target = found
        if not rel.startswith(WRITABLE_PREFIXES):
            return _fail(403, "this file is read-only here")
        new = payload["text"].encode("utf-8")
        if len(new) > MAX_BYTES:
            return _fail(413, "text is larger than the reader saves (2 MB)")
        old = target.read_bytes()
        if payload.get("sha") != _sha(old):
            return _fail(409, "the file changed since you opened it")
        backup = _keep_backup(root, rel, old)
        _write_atomic(target, new)
        return jsonify({"ok": True, "path": rel, "sha": _sha(new), "backup": backup})
