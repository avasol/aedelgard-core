"""What's new and notices.

Moved out of ``tower/app.py::create_tower`` unchanged; ``create_tower`` calls the
register functions below and hands each the helpers it reads.
"""
from flask import jsonify, request


def register_notices(app, *, _mind_dirs, _data_root):
    """What's new, and the notice list, post and dismiss."""
    # ── Cache usage (real, from the agent's last API call) ───────
    @app.route("/api/whatsnew", methods=["GET"])
    def api_whatsnew():
        """THE CRIER: baked release notes + whether the one-shot toast is owed."""
        from harness import crier
        return jsonify(crier.pending(_mind_dirs()["config"]))

    @app.route("/api/whatsnew/seen", methods=["POST"])
    def api_whatsnew_seen():
        from harness import crier
        crier.dismiss(_mind_dirs()["config"])
        return jsonify({"ok": True})

    # ── THE QUIET WINDOW: the only popup source (malfunction / urgent / proposal) ──
    @app.route("/api/notices", methods=["GET"])
    def api_notices():
        from harness import notices
        return jsonify({"notices": notices.pending(_data_root())})

    @app.route("/api/notices", methods=["POST"])
    def api_notices_post():
        from harness import notices
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            return jsonify({"error": "expected a JSON object"}), 400
        try:
            n = notices.raise_notice(_data_root(), d.get("kind"), d.get("title"),
                                     d.get("text") or "", key=d.get("key"))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if n is None:
            return jsonify({"error": "could not record notice"}), 500
        return jsonify(n), 201

    @app.route("/api/notices/<notice_id>/dismiss", methods=["POST"])
    def api_notices_dismiss(notice_id):
        from harness import notices
        if notices.dismiss(_data_root(), notice_id):
            return jsonify({"ok": True})
        return jsonify({"error": "unknown notice"}), 404
