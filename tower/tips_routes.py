"""THE TIPS' ROUTES (harness/tips.py, docs/SPEC_tips.md).

    GET  /api/tips/next          {"tip": {...}} or {"tip": null}
    GET  /api/tips/next?more=1   the person asked for another: no wait between tips
    POST /api/tips/<id>/seen     the person has seen it; the next one waits
    POST /api/tips/pause         no tips for a month

``tower/app.py`` is at its line ceiling, so these live here and
``register_next_ui`` registers them once.
"""
from __future__ import annotations

import os
from pathlib import Path

from flask import jsonify, request

from harness import keychain, tips


def register_tips(app, agent) -> None:
    def dotenv() -> Path:
        return Path(os.environ.get("AEDELGARD_DOTENV") or Path(__file__).resolve().parents[1] / ".env")

    def data_root() -> Path:
        mem = getattr(getattr(agent, "memory", None), "memory_dir", None)
        return Path(mem).resolve().parent if isinstance(mem, (str, Path)) else dotenv().resolve().parent

    def facts() -> set:
        """The key slots this body holds, plus "aedk" when it has an Aedelgard key,
        plus "steward_dreamer" while those two rhythms are switched on."""
        from harness.steward_dreamer import switched_on
        rhythms = {"steward_dreamer"} if switched_on() else set()
        try:
            st = keychain.state(dotenv(), data_root())
        except (ValueError, OSError):
            return rhythms
        held = {k["slot"] for k in st["brains"] + st["capabilities"] if k["has_key"]}
        return held | rhythms | ({"aedk"} if st["aedk"]["present"] else set())

    @app.route("/api/tips/next", methods=["GET"])
    def api_tips_next():
        eager = request.args.get("more") == "1"
        return jsonify({"tip": tips.next_tip(data_root(), facts(), eager=eager)})

    @app.route("/api/tips/<tip_id>/seen", methods=["POST"])
    def api_tips_seen(tip_id):
        if not tips.mark_seen(data_root(), tip_id):
            return jsonify({"error": "No such tip."}), 404
        return jsonify({"seen": tip_id})

    @app.route("/api/tips/pause", methods=["POST"])
    def api_tips_pause():
        tips.pause(data_root())
        return jsonify({"paused": True})
