"""THE MIND'S WRITES FROM TOWER.

    POST /api/lodge/remove   {"slug"}          set one of the mind's own skills
                                               aside into skills/_removed/
                                               (Knowledge > Skills, signal-skills.js)
    POST /api/scars/retire   {"id", "reason"}  retire one lesson (no page calls it
                                               since the Mind page left; Scars &
                                               Grafts asks the mind instead)

Both are the human's hand, spoken into the daily log, and both answer with the
list the page redraws from. A removed skill is moved, never erased.

``tower/app.py`` is at its line ceiling, so the routes live here and
``register_next_ui`` registers them once.
"""
from __future__ import annotations

from flask import jsonify, request


def register_mind(app, agent) -> None:
    @app.route("/api/lodge/remove", methods=["POST"])
    def api_lodge_remove():
        data = request.get_json(force=True, silent=True) or {}
        slug = str(data.get("slug") or "").strip()
        try:
            ok = agent.memory.remove_skill(slug)
        except Exception:
            ok = False
        if not ok:
            return jsonify({"error": f"no such skill of the mind's own: {slug!r}"}), 404
        return jsonify({"ok": True, "skills": agent.memory.skill_inventory()})

    @app.route("/api/scars/retire", methods=["POST"])
    def api_scars_retire():
        from harness import scars
        from tower.keychain_routes import approval_token_valid

        data = request.get_json(force=True, silent=True) or {}
        why = str(data.get("reason") or "").strip()[:200]
        # Attribution must be honest: only a request carrying the per-boot
        # approval token is the human's own hand in the chat window. A bare
        # local POST (a CLI, a misbehaving process) is logged as what it is.
        if approval_token_valid(app):
            by = "by the human, via Tower > Mind"
        else:
            by = "via Tower > Mind (unauthenticated local request)"
        msg = scars.retire(str(data.get("id") or ""), reason=f"{why}, {by}" if why else by)
        if msg.startswith("FAILED"):
            return jsonify({"error": msg}), 404
        return jsonify({"ok": True, "scars": scars.list_scars(), "max": scars.MAX_SCARS})
