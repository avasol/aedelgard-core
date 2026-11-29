"""THE LAN GUARD'S SWITCH — the Tower's side of harness/guard_mcp.py.

    GET  /api/guard-mcp          is it on, is it listening, and where
    POST /api/guard-mcp          {"enabled": bool} opens or closes the port
    GET  /api/guard-mcp/setup    the address, the token and the one-line command
                                 for the other agent (409 while it is off)
    GET  /api/guard-mcp/skill    the standard SKILL.md for the other agent

``tower/app.py`` is at its line ceiling, so the routes live here and
``register_next_ui`` registers them once. Registering also opens the port if
the switch on disk says on.
"""
from __future__ import annotations

from flask import Response, jsonify, request

from harness import guard_mcp


def register_guard_mcp(app, data_root):
    guard_mcp.apply(data_root)

    @app.route("/api/guard-mcp", methods=["GET", "POST"])
    def api_guard_mcp():
        if request.method == "POST":
            data = request.get_json(silent=True) or {}
            if not isinstance(data.get("enabled"), bool):
                return jsonify({"error": "enabled must be true or false"}), 400
            return jsonify(guard_mcp.set_enabled(data_root, data["enabled"]))
        return jsonify(guard_mcp.state(data_root))

    @app.route("/api/guard-mcp/setup")
    def api_guard_mcp_setup():
        st = guard_mcp.state(data_root)
        if not st["running"]:
            return jsonify({"error": "The guard is not listening."}), 409
        token = guard_mcp.load(data_root)["token"]
        return jsonify({"url": st["url"], "token": token, "command": guard_mcp.client_command(st["url"], token)})

    @app.route("/api/guard-mcp/skill")
    def api_guard_mcp_skill():
        st = guard_mcp.state(data_root)
        text = guard_mcp.skill_md(st["url"] or "the address shown in the Tower")
        return Response(text, mimetype="text/markdown",
                        headers={"Content-Disposition": 'attachment; filename="SKILL.md"'})
