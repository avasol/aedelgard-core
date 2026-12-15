"""Scars on the palace map (harness/scar_map.py), drawn by tower/static/palace-scars.js.

    GET /api/palace/scars   every scar with the drawer where it was earned, the
                            drawers that name it, and its crossings since

A pure read that never 500s: a palace or trail that cannot be read answers
an empty list and the error, and the viewer says so.
"""
from __future__ import annotations

import logging
from pathlib import Path

from flask import jsonify

log = logging.getLogger("aedelgard.tower")


def register_scar_map(app, data_root_path: Path) -> None:
    @app.get("/api/palace/scars")
    def palace_scars():
        from harness import scar_map
        try:
            return jsonify(scar_map.scar_map(data_root_path))
        except Exception as e:
            log.warning("scar map failed: %s", e)
            return jsonify({"scars": [], "fires_total": 0, "placed": 0, "unplaced": 0,
                            "error": f"{type(e).__name__}: {e}"})
