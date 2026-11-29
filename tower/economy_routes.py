"""The Brain & Drone page's two routes (SPEC_brain_drone_page.md section 5).

    GET  /api/economy         the ledgers' figures, read-only, no model call
    POST /api/drone/suggest   ask Aedelsten for a drone among the models held

Neither changes anything on disk. The suggestion is the ranking the /drone
command already uses; selecting a drone stays with /drone use. ``tower/app.py``
is at its line ceiling, so these live here and ``tower/next_ui.py`` registers them.
"""
from __future__ import annotations

import os
from pathlib import Path

from flask import jsonify

from harness import commands, economy

_NO_KEY = "No model key is held yet. Add one under Keys, then ask again."
_NO_ANSWER = ("Aedelsten gave no suggestion. Either it could not be reached, or none of the models "
              "you hold a key for fits a drone's budget; the Body cannot tell the two apart.")
_NO_DOOR = "This Body cannot ask Aedelsten right now."


def _pick(row: dict) -> dict:
    return {k: row.get(k) for k in ("provider", "id", "label", "price", "tier")}


def suggest(ctx) -> dict:
    """Aedelsten's drone pick among the held models. Reads and asks; selects nothing."""
    out = {"asked": None, "suggestion": None, "others": [], "current": None,
           "is_current": False, "use_command": None, "reason": ""}
    if ctx is None:
        return dict(out, reason=_NO_DOOR)
    current = commands._current_drone(ctx)
    if current:
        out["current"] = {"source": current[0], "model": current[1]}
    held = list(ctx.held_providers())
    if not held:
        return dict(out, reason=_NO_KEY)
    out["asked"] = {"task": "coding", "features": "tool_use",
                    "budget_per_1m": commands.DRONE_BUDGET_PER_1M, "providers": held}
    ranked = commands._drone_ranked(ctx)
    if not ranked:
        return dict(out, reason=_NO_ANSWER)
    top = _pick(ranked[0])
    out.update(suggestion=top, others=[_pick(r) for r in ranked[1:5]],
               is_current=current == (top["provider"], top["id"]),
               use_command=f"/drone use {top['provider']} {top['id']}")
    return out


def register_economy_routes(app, agent) -> None:
    def data_root() -> Path:
        mem = getattr(getattr(agent, "memory", None), "memory_dir", None)
        if isinstance(mem, (str, Path)):
            return Path(mem).resolve().parent
        dotenv = os.environ.get("AEDELGARD_DOTENV") or Path(__file__).resolve().parents[1] / ".env"
        return Path(dotenv).resolve().parent

    @app.route("/api/economy", methods=["GET"])
    def api_economy():
        resp = jsonify(economy.report(data_root()))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/api/drone/suggest", methods=["POST"])
    def api_drone_suggest():
        try:
            return jsonify(suggest(commands.context_for("tower")))
        except Exception:  # noqa: BLE001 - the page gets a sentence, never a 500
            return jsonify({"asked": None, "suggestion": None, "others": [], "current": None,
                            "is_current": False, "use_command": None, "reason": _NO_DOOR})
