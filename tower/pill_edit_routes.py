"""YOUR OWN PILLS, KEPT — the operator's pill edits survive a reload.

    GET  /api/pill-edits
        every kept edit: {key: {"removed": [...], "added": [...]}}
    POST /api/pill-edits
        {"key", "removed": [...], "added": [...]} replaces one row's edit; both
        lists empty forgets it

``key`` names one pill row: its pill group id (the same live and after a
reload), else a hash of the mind's labels (signal-pill-edit.js).
The edits live in ``<data_root>/config/pill_edits.json`` (the newest 300 rows),
so every browser on this body sees them. The mind's own pills and the other
surfaces are untouched. Nothing here asks a model anything.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from flask import jsonify, request

from harness.atomic_write import write_text_atomic

_KEEP = 300
_MAX_KEY = 120
_MAX_LABELS = 20


def _path(data_root) -> Path:
    return Path(data_root) / "config" / "pill_edits.json"


def _load(data_root) -> dict:
    try:
        data = json.loads(_path(data_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _labels(raw) -> list:
    if not isinstance(raw, list):
        return []
    out = []
    for label in raw:
        text = str(label).strip()
        if text and text not in out:
            out.append(text)
    return out[:_MAX_LABELS]


def save(data_root, key, removed, added) -> dict:
    """Keep one row's edit (or forget it when both lists are empty)."""
    edits = _load(data_root)
    removed, added = _labels(removed), _labels(added)
    if removed or added:
        edits[key] = {"removed": removed, "added": added, "at": time.time()}
    else:
        edits.pop(key, None)
    if len(edits) > _KEEP:
        newest = sorted(edits, key=lambda k: edits[k].get("at", 0))[-_KEEP:]
        edits = {k: edits[k] for k in newest}
    path = _path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(edits, ensure_ascii=False, indent=1))
    return edits


def register_pill_edits(app, data_root) -> None:
    @app.get("/api/pill-edits")
    def pill_edits_get():
        return jsonify({"ok": True, "edits": _load(data_root)})

    @app.post("/api/pill-edits")
    def pill_edits_post():
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            data = {}
        key = str(data.get("key") or "").strip()
        if not key or len(key) > _MAX_KEY:
            return jsonify({"ok": False, "error": "a pill row needs a key"}), 400
        save(data_root, key, data.get("removed"), data.get("added"))
        return jsonify({"ok": True})
