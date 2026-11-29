"""Extensions: list, approve, disable, export, import, and the catalogue.

Moved out of ``tower/app.py::create_tower`` unchanged; ``create_tower`` calls the
register functions below and hands each the helpers it reads.
"""
import logging
import re

from flask import Response, jsonify, request

log = logging.getLogger("aedelgard.tower")


def register_extensions(app, *, _data_root, _aedk_and_broker, _ring_load):
    """The extension routes."""
    # ── EXTENSIONS (THE ANNEX) — the pane's read + approve + disable ──
    _EXT_WARNING = ("Code extensions run with the same power as Aedelgard "
                    "itself. Approve only code you trust.")

    @app.route("/api/extensions")
    def api_extensions():
        from harness import body_identity, capabilities, extensions, keyring as kr
        root = _data_root()
        aedk, _broker = _aedk_and_broker()
        try:
            masked_ring = kr.masked(_ring_load(aedk))
        except Exception as exc:
            log.warning(f"extensions: capability ring unavailable ({exc})")
            masked_ring = {}
        return jsonify({"extensions": extensions.discover(root),
                        "capabilities": capabilities.capability_cards(
                            extensions.discover(root), masked_ring),
                        "body": body_identity.body_info(root),
                        "bodies": body_identity.bodies(root),
                        "warning": _EXT_WARNING})

    @app.route("/api/extensions/<name>/approve", methods=["POST"])
    def api_extensions_approve(name):
        from harness import extensions
        root = _data_root()
        try:
            extensions.approve(root, name)
        except extensions.ExtensionError as exc:
            return jsonify({"error": str(exc)}), 404
        try:
            from harness import ext_runtime
            ext_runtime.reload(root)
        except Exception as exc:
            log.warning(f"extensions: reload after approve failed ({exc})")
        fresh = {e["name"]: e for e in extensions.discover(root)}
        return jsonify({"status": "ok", "extension": fresh.get(name)})

    @app.route("/api/extensions/<name>/disable", methods=["POST"])
    def api_extensions_disable(name):
        from harness import extensions
        root = _data_root()
        try:
            extensions.disable(root, name)
        except extensions.ExtensionError as exc:
            return jsonify({"error": str(exc)}), 404
        try:
            from harness import ext_runtime
            ext_runtime.reload(root)
        except Exception as exc:
            log.warning(f"extensions: reload after disable failed ({exc})")
        fresh = {e["name"]: e for e in extensions.discover(root)}
        return jsonify({"status": "ok", "extension": fresh.get(name)})

    @app.route("/api/extensions/<name>/export")
    def api_extensions_export(name):
        from harness import extensions, ext_signing
        root = _data_root()
        sign = request.args.get("sign") in ("1", "true", "yes")
        try:
            blob = extensions.export_aedext(root, name, sign=sign)
        except extensions.ExtensionError as exc:
            return jsonify({"error": str(exc)}), 404
        except ext_signing.SigningError as exc:
            return jsonify({"error": str(exc)}), 500
        version = ""
        for e in extensions.discover(root):
            if e.get("name") == name:
                version = e.get("version") or ""
        fname = f"{name}-{version}.aedext" if version else f"{name}.aedext"
        return Response(blob, mimetype="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{fname}"'})

    @app.route("/api/extensions/<name>/outbox/<filename>")
    def api_extensions_outbox(name, filename):
        """Serve a file an extension saved to its local/outbox/ (per body)."""
        from flask import send_file
        from harness import extensions
        if not extensions._NAME_RE.match(name):
            return jsonify({"error": "no such file"}), 404
        if not re.match(r"^[0-9]+-[0-9]+\.(mp3|wav|ogg|png|jpg|webp)$", filename):
            return jsonify({"error": "no such file"}), 404
        outbox = extensions.extensions_dir(_data_root()) / name / "local" / "outbox"
        try:
            base = outbox.resolve()
            target = (outbox / filename).resolve()
        except OSError:
            return jsonify({"error": "no such file"}), 404
        if target != base and base not in target.parents:
            return jsonify({"error": "no such file"}), 404
        if not target.is_file():
            return jsonify({"error": "no such file"}), 404
        mime = {"mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg",
                "png": "image/png", "jpg": "image/jpeg",
                "webp": "image/webp"}[target.suffix.lstrip(".").lower()]
        return send_file(str(target), mimetype=mime)

    @app.route("/api/extensions/author")
    def api_extensions_author():
        """This mind's author identity: the PUBLIC fingerprint only, never the key."""
        from harness import ext_signing, extensions
        p = extensions.author_key_path(_data_root())
        if not p.is_file():
            return jsonify({"fingerprint": None})
        try:
            k = ext_signing.load_key(p)
        except ext_signing.SigningError as exc:
            return jsonify({"fingerprint": None, "error": str(exc)})
        return jsonify({"fingerprint": ext_signing.fingerprint(k["public"])})

    @app.route("/api/extensions/import", methods=["POST"])
    def api_extensions_import():
        """Import an .aedext. Raw body, Content-Type application/octet-stream
        only: a plain cross-site <form> cannot send that type without a CORS
        preflight, which the Tower never grants. Arrives awaiting approval."""
        from harness import extensions
        ctype = (request.content_type or "").split(";")[0].strip().lower()
        if ctype != "application/octet-stream":
            return jsonify({"error": "send the .aedext as application/octet-stream"}), 415
        if (request.content_length or 0) > extensions.AEDEXT_MAX_BYTES:
            return jsonify({"error": "package too large"}), 413
        blob = request.get_data(cache=False)
        if len(blob) > extensions.AEDEXT_MAX_BYTES:
            return jsonify({"error": "package too large"}), 413
        replace = request.args.get("replace") in ("1", "true", "yes")
        new_author = request.args.get("new_author") in ("1", "true", "yes")
        try:
            rec = extensions.import_aedext(_data_root(), blob, replace=replace,
                                           new_author=new_author)
        except extensions.ExtensionError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"status": "ok", "extension": rec})

    @app.route("/api/extensions/catalogue")
    def api_extensions_catalogue():
        from harness import ext_catalogue
        try:
            return jsonify(ext_catalogue.load_index(_data_root()))
        except ext_catalogue.CatalogueError as exc:
            return jsonify({"error": str(exc)}), 502

    @app.route("/api/extensions/catalogue/<name>/install", methods=["POST"])
    def api_extensions_catalogue_install(name):
        from harness import ext_catalogue
        root = _data_root()
        payload = request.get_json(silent=True) or {}
        replace = bool(payload.get("replace"))
        new_author = bool(payload.get("new_author"))
        try:
            if new_author:
                rec = ext_catalogue.install(root, name, replace=replace, new_author=True)
            else:
                rec = ext_catalogue.install(root, name, replace=replace)
        except ext_catalogue.CatalogueError as exc:
            return jsonify({"error": str(exc)}), 400
        try:
            from harness import ext_runtime
            ext_runtime.reload(root)
        except Exception as exc:
            log.warning(f"extensions: reload after catalogue install failed ({exc})")
        return jsonify({"status": "ok", "extension": rec})

    @app.route("/api/extensions/catalogue/recalls", methods=["POST"])
    def api_extensions_catalogue_recalls():
        from harness import ext_catalogue
        return jsonify(ext_catalogue.refresh_recalls(_data_root()))

    @app.route("/api/extensions/<name>/routines/<routine_id>/home", methods=["POST"])
    def api_extensions_routine_home(name, routine_id):
        from harness import extensions
        root = _data_root()
        try:
            extensions.set_home(root, name, routine_id)
        except extensions.ExtensionError as exc:
            return jsonify({"error": str(exc)}), 404
        fresh = {e["name"]: e for e in extensions.discover(root)}
        return jsonify({"status": "ok", "extension": fresh.get(name)})
