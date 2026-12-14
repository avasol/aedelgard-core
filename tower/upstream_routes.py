"""THE UPSTREAM WATCH in Tower (harness/upstream_watch.py).

    GET  /api/upstream/mempalace           what this body runs vs the latest on
                                           PyPI, and the maintainer's options
    POST /api/upstream/mempalace/check     ask PyPI now
    POST /api/upstream/mempalace/decision  {"action": snooze|ignore|unignore|
                                           notes|upgrade_test, "version": "x.y.z"}

All three answer {"enabled": false} on a machine that has not opted in, so a
body in an ordinary user's hands shows nothing and asks PyPI nothing. The
notice is drawn by tower/static/signal-upstream.js, outside the conversation.
"""
from __future__ import annotations

from pathlib import Path

from flask import jsonify, request


def register_upstream(app, data_root_path: Path, *, start_thread: bool = True) -> None:
    from harness import upstream_watch as uw

    def _root():
        return Path(data_root_path)

    if start_thread:
        uw.start(_root)

    @app.get("/api/upstream/mempalace")
    def upstream_status():
        if uw.enabled(_root()):
            uw.check(_root())   # no-op while the last answer is fresh
        return jsonify(uw.status(_root()))

    @app.post("/api/upstream/mempalace/check")
    def upstream_check():
        if not uw.enabled(_root()):
            return jsonify({"enabled": False}), 404
        uw.check(_root(), force=True)
        return jsonify(uw.status(_root()))

    @app.post("/api/upstream/mempalace/decision")
    def upstream_decision():
        if not uw.enabled(_root()):
            return jsonify({"enabled": False}), 404
        d = request.get_json(silent=True) or {}
        version = str(d.get("version") or "")
        if not version:
            return jsonify({"error": "version required"}), 400
        try:
            uw.decide(_root(), str(d.get("action") or ""), version)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify(uw.status(_root()))
