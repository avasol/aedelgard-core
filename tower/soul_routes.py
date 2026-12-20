"""THE SOUL GALLERY'S ROUTES (harness/soul_gallery.py).

    GET  /api/soul/gallery   the current soul, the stock souls, the archive
    POST /api/soul/choose    {"template": id} or {"archive": name}; answers
                             with the gallery and the name of any soul it
                             archived first
    POST /api/soul/waiver    signs the persona waiver, or {"on": false} takes
                             it back; answers {"waiver_signed"}

``tower/app.py`` is at its line ceiling, so the routes live here and
``register_next_ui`` registers them once.
"""
from __future__ import annotations

from pathlib import Path

from flask import jsonify, request

from harness import soul_gallery


def register_soul(app, agent, data_root: Path) -> None:
    def config_dir() -> Path:
        cfg = getattr(getattr(agent, "memory", None), "config_dir", None)
        return Path(cfg) if isinstance(cfg, (str, Path)) else Path(data_root) / "config"

    def local() -> bool:
        return getattr(getattr(agent, "provider", None), "name", None) == "local"

    @app.route("/api/soul/gallery", methods=["GET"])
    def api_soul_gallery():
        return jsonify(soul_gallery.waive_for_local(
            soul_gallery.gallery(config_dir(), data_root), local()))

    @app.route("/api/soul/choose", methods=["POST"])
    def api_soul_choose():
        body = request.get_json(silent=True) or {}
        template, archive = body.get("template"), body.get("archive")
        if not isinstance(template, str) and not isinstance(archive, str):
            return jsonify({"error": "Say which soul: template or archive."}), 400
        try:
            return jsonify(soul_gallery.waive_for_local(soul_gallery.choose(
                config_dir(), data_root,
                template=template if isinstance(template, str) else None,
                archive=None if isinstance(template, str) else archive), local()))
        except LookupError:
            return jsonify({"error": "No such soul."}), 404

    @app.route("/api/soul/waiver", methods=["POST"])
    def api_soul_waiver():
        if (request.get_json(silent=True) or {}).get("on") is False:
            soul_gallery.unsign_waiver(config_dir())
            return jsonify({"waiver_signed": None})
        return jsonify({"waiver_signed": soul_gallery.sign_waiver(config_dir())})
