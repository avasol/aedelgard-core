"""THE FIRST-RUN QUESTIONS: whether they are due, and that they were shown.

    GET  /api/first-run   {"due": bool}
    POST /api/first-run   {"done": true}; writes <data>/config/first_run.json
    GET  /api/first-run/tips   {"armed": bool, "dismissed": [ids]}
    POST /api/first-run/tips   {"dismiss": id} or {"dismiss_all": true}

The questions (tower/static/signal-welcome.js) are due on a mind nobody has
spoken to yet, until they are answered or skipped. A mind with a life, or one
restored from a backup, is never asked. The settings themselves are written
through the routes they already have; this pair keeps only the marker.

The first-look tips (tower/static/signal-first-look.js) are the bubbles that point at the chat
page's controls on a new mind. Whether they are armed is decided once, the
first time the page asks: a mind nobody has spoken to yet gets them, a mind
with a life (an upgrade) never does. Each tip is closed on its own; the closed
ones are kept in <data>/config/first_run_tips.json.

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
TIPS = "first_run_tips.json"


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def register_first_run(app, agent, data_root: Path) -> None:
    marker = Path(data_root) / "config" / MARKER
    tips = Path(data_root) / "config" / TIPS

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

    def tips_state() -> dict:
        try:
            state = json.loads(tips.read_text(encoding="utf-8"))
            if isinstance(state, dict) and isinstance(state.get("dismissed"), list):
                return state
        except (OSError, ValueError):
            pass
        armed = agent is not None and mind_sync.never_spoken_to(data_root)
        state = {"armed": armed, "dismissed": []}
        _write(tips, state)
        return state

    @app.route("/api/first-run/tips", methods=["GET"])
    def api_first_run_tips():
        state = tips_state()
        return jsonify({"armed": bool(state.get("armed")), "dismissed": state["dismissed"]})

    @app.route("/api/first-run/tips", methods=["POST"])
    def api_first_run_tips_dismiss():
        body = request.get_json(silent=True) or {}
        state = tips_state()
        if body.get("dismiss_all") is True:
            state["armed"] = False
        elif isinstance(body.get("dismiss"), str) and 0 < len(body["dismiss"]) <= 40:
            if body["dismiss"] not in state["dismissed"]:
                state["dismissed"].append(body["dismiss"])
        else:
            return jsonify({"error": "Say dismiss: <tip id>, or dismiss_all: true."}), 400
        _write(tips, state)
        return jsonify({"armed": bool(state.get("armed")), "dismissed": state["dismissed"]})
