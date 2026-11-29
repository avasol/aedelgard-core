"""Channels: list, pair, unpair, default and home; and the body's name.

Moved out of ``tower/app.py::create_tower`` unchanged; ``create_tower`` calls the
register functions below and hands each the helpers it reads.
"""
import logging

from flask import jsonify, request

log = logging.getLogger("aedelgard.tower")


def register_channels(app, *, _data_root):
    """The channel routes and the body's name."""
    # ── CHANNELS (SPEC_channels.md §5/§6/§10) ──────────────────────────
    def _channel_record(root, name):
        from harness import extensions
        for rec in extensions.discover(root):
            if rec.get("name") == name and rec.get("kind") == "channel":
                return rec
        return None

    @app.route("/api/channels")
    def api_channels():
        from harness import body_identity, extensions, ext_runtime
        from harness.channel_owners import Owners
        root = _data_root()
        owners = Owners(root)
        runtime = ext_runtime.current()
        live = runtime.channels() if runtime is not None else {}
        elsewhere = runtime.elsewhere if runtime is not None else {}
        dormant = runtime.dormant if runtime is not None else {}
        body_id = body_identity.body_info(root).get("body_id")
        place = owners.default_place()
        channels = []
        for rec in extensions.discover(root):
            if rec.get("kind") != "channel":
                continue
            name = rec["name"]
            ch = live.get(name)
            if ch is not None:
                try:
                    state = "connected" if ch.connected() else "disconnected"
                except Exception:
                    state = "disconnected"
            elif name in elsewhere:
                state = "elsewhere"
            elif name in dormant:
                state = "dormant"
            else:
                state = rec.get("state")
            home = extensions.channel_home(root, name)
            channels.append({
                "name": name,
                "title": rec.get("title"),
                "state": state,
                "account": ch.account() if ch is not None else None,
                "home": home,
                "here": home == body_id,
                "owners": [{"sender": str(b.get("sender")), "name": b.get("name")}
                           for b in owners.bound(name)],
                "strangers": owners.strangers(name),
                "default": bool(place and place.get("ext") == name),
            })
        return jsonify({"channels": channels, "default_place": place})

    @app.route("/api/channels/<name>/pair", methods=["POST"])
    def api_channels_pair(name):
        from harness.channel_owners import Owners
        root = _data_root()
        if _channel_record(root, name) is None:
            return jsonify({"error": f"no channel named {name!r}"}), 404
        code = Owners(root).start_pairing(name)
        return jsonify({"code": code, "expires_in": 600})

    @app.route("/api/channels/<name>/unpair", methods=["POST"])
    def api_channels_unpair(name):
        from harness.channel_owners import Owners
        root = _data_root()
        if _channel_record(root, name) is None:
            return jsonify({"error": f"no channel named {name!r}"}), 404
        payload = request.get_json(silent=True) or {}
        Owners(root).unbind(name, payload.get("sender"))
        return jsonify({"status": "ok"})

    @app.route("/api/channels/<name>/default", methods=["POST"])
    def api_channels_default(name):
        from harness import ext_runtime
        from harness.channel_owners import Owners
        root = _data_root()
        if _channel_record(root, name) is None:
            return jsonify({"error": f"no channel named {name!r}"}), 404
        owners = Owners(root)
        conv = owners.conv_for(name)
        if conv is None:
            return jsonify({"error": "No one is paired on this channel yet."}), 400
        owners.set_default_place(name, conv)
        try:
            if ext_runtime._attached is not None:
                ext_runtime._attached[1].set_default(name)
        except Exception as exc:
            log.warning(f"channels: could not set hub default ({exc})")
        return jsonify({"status": "ok", "default_place": owners.default_place()})

    @app.route("/api/channels/<name>/home", methods=["POST"])
    def api_channels_home(name):
        from harness import extensions, ext_runtime
        root = _data_root()
        try:
            extensions.set_channel_home(root, name)
        except extensions.ExtensionError as exc:
            return jsonify({"error": str(exc)}), 404
        try:
            ext_runtime.reload(root)
        except Exception as exc:
            log.warning(f"channels: reload after home move failed ({exc})")
        return jsonify({"status": "ok"})

    @app.route("/api/body/name", methods=["POST"])
    def api_body_name():
        from harness import body_identity
        root = _data_root()
        payload = request.get_json(silent=True) or {}
        try:
            body_identity.rename(root, payload.get("name"))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        body_identity.register(root)
        return jsonify({"status": "ok", "body": body_identity.body_info(root)})
