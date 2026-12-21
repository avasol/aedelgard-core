"""WAKE OUTCOMES, read by the Tower (harness/wake_outcomes.py).

    GET /api/wakes?limit=N&channel=C   the newest wake outcomes first: what
                                       woke the mind and how it ended (acted,
                                       reported, silent, failed, capped,
                                       logged), with the reason

Read only. The activity rail reads it through the pulse (tower/pulse_routes.py).
"""
from __future__ import annotations

from flask import jsonify, request

from harness import wake_outcomes


def register_wakes(app, data_root) -> None:

    @app.get("/api/wakes")
    def wakes_get():
        try:
            limit = max(1, min(100, int(request.args.get("limit", 20))))
        except ValueError:
            limit = 20
        channel = request.args.get("channel") or None
        return jsonify({"wakes": wake_outcomes.recent(data_root, limit=limit, channel=channel)})
