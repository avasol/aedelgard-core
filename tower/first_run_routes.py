"""THE FIRST-RUN QUESTIONS: whether they are due, and that they were shown.

    GET  /api/first-run   {"due": bool}
    POST /api/first-run   {"done": true}; writes <data>/config/first_run.json

The questions (tower/static/signal-welcome.js) are due on a mind nobody has
spoken to yet, until they are answered or skipped. A mind with a life, or one
restored from a backup, is never asked. The settings themselves are written
through the routes they already have; this pair keeps only the marker.

``tower/app.py`` is at its line ceiling, so the routes live here and
``register_next_ui`` registers them once.
"""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

from flask import jsonify, request

from harness import mind_sync

MARKER = "first_run.json"


def register_first_run(app, agent, data_root: Path) -> None:
    marker = Path(data_root) / "config" / MARKER

    def due() -> bool:
        return agent is not None and not marker.exists() and mind_sync.never_spoken_to(data_root)

    @app.route("/api/first-run", methods=["GET"])
    def api_first_run():
        return jsonify({"due": due()})

    @app.route("/api/first-run", methods=["POST"])
    def api_first_run_done():
        body = request.get_json(silent=True) or {}
        if body.get("done") is not True:
            return jsonify({"error": "Say done: true."}), 400
        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
        marker.parent.mkdir(parents=True, exist_ok=True)
        tmp = marker.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"done": True, "at": stamp}), encoding="utf-8")
        os.replace(tmp, marker)
        return jsonify({"due": False})
