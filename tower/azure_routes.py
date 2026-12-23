"""AZURE WAKE: the webhook door and the settings behind it (harness/azure_wake.py).

    GET  /api/azure/wake      door, cap, month's spend, credential state (never
                              the secret or token), what is watched, the rules
    POST /api/azure/wake      {door, cap_usd, token, secret}: the Keys page. A
                              door other than "off" needs a monthly cap; the
                              webhook door needs a secret, the poll door a
                              token. Both go to the sealed ring, never to
                              settings.json.
    POST /api/azure/rules     {id, then}: one rule in Routines

    POST /api/azure/webhook
        An Azure DevOps service hook delivery. Answered only when the webhook
        door is on and the body is fully set (404 otherwise, like an absent
        door). Azure does not sign deliveries, so the subscription's Basic
        authentication must carry the secret as its password (401 otherwise).
        Relevant events on watched items are queued; the scheduler's Azure loop
        turns them into one wake. Each delivery is also written into the
        watched PR's record for the chat page's strip (harness/azure_life.py).

The login gate stands aside for this one path (tower/login_routes.py): Azure
cannot log in, and the Basic authentication is its proof. The host gate still
applies, so the public name Azure calls must be in TOWER_ALLOWED_HOSTS.

Azure DevOps settings: Project settings > Service hooks > Web Hooks, one
subscription per event: Pull request created, Pull request updated, Pull
request commented on, Build completed. URL https://<host>/api/azure/webhook,
Basic authentication with any user name and the secret as the password.
"""
from __future__ import annotations

import json
import logging

from flask import Flask, jsonify, request

log = logging.getLogger("aedelgard.azure_routes")

PATH = "/api/azure/webhook"


def register_azure(app: Flask, data_root=None) -> None:
    from harness import azure_wake as aw
    if data_root is not None and aw._DATA_ROOT is None:
        aw.configure(data_root)

    @app.get("/api/azure/wake")
    def azure_wake_get():
        if aw._DATA_ROOT is None:
            return jsonify({"error": "This body has no data folder"}), 503
        return jsonify(aw.status())

    @app.post("/api/azure/wake")
    def azure_wake_post():
        if aw._DATA_ROOT is None:
            return jsonify({"error": "This body has no data folder"}), 503
        data = request.get_json(silent=True) or {}
        door = data.get("door", aw.settings()["door"])
        cap = aw._money(data["cap_usd"]) if "cap_usd" in data else aw.cap_usd()
        if door != "off" and cap is None:
            return jsonify({"error": "Set a monthly cap first. No cap, no wakes."}), 400
        secret, token = data.get("secret"), data.get("token")
        if any(v is not None and not isinstance(v, str) for v in (secret, token)):
            return jsonify({"error": "The secret and the token must be text."}), 400
        if door == "webhook" and not (secret or "").strip() and not aw.secret():
            return jsonify({"error": "The webhook door needs a secret, the same password you give Azure DevOps."}), 400
        if door == "poll" and not (token or "").strip() and not aw.token():
            return jsonify({"error": "The poll door needs a personal access token with Code (Read) and Build (Read)."}), 400
        try:
            if secret is not None:
                aw.store(aw.SECRET_SLOT, secret.strip())
            if token is not None:
                aw.store(aw.PAT_SLOT, token.strip())
            aw.save_settings({k: v for k, v in (("door", door), ("cap_usd", data.get("cap_usd")))
                              if k == "door" or k in data})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:  # noqa: BLE001 - a ring that will not open says so
            log.warning("Azure wake settings not saved: %s", e)
            return jsonify({"error": f"Could not save: {e}"}), 500
        return jsonify(aw.status())

    @app.post("/api/azure/rules")
    def azure_rules_post():
        if aw._DATA_ROOT is None:
            return jsonify({"error": "This body has no data folder"}), 503
        data = request.get_json(silent=True) or {}
        try:
            aw.save_settings({"rules": {str(data.get("id")): str(data.get("then"))}})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify(aw.status())

    @app.post(PATH)
    def azure_webhook():
        if aw.mode() != "webhook" or not aw.ready():
            return jsonify({"error": "Not found"}), 404
        if not aw.verify(request.headers.get("Authorization", "")):
            log.warning("Azure webhook: bad credentials from %s", (request.remote_addr or "")[:64])
            resp = jsonify({"error": "Bad credentials"})
            resp.headers["WWW-Authenticate"] = 'Basic realm="aedelgard"'
            return resp, 401
        try:
            payload = json.loads(request.get_data(cache=False).decode("utf-8"))
        except ValueError:
            return jsonify({"error": "Body is not JSON"}), 400
        payload = payload if isinstance(payload, dict) else {}
        try:
            from harness import azure_life
            azure_life.hear(payload)          # before offer: a completing PR leaves the watch there
        except Exception as e:  # noqa: BLE001 - the page's record never costs a wake
            log.warning("Azure PR life: delivery not recorded: %s", e)
        events, closed = aw.from_webhook(payload, get=aw._get if aw.token() else None)
        queued = aw.offer(events, closed)
        return jsonify({"ok": True, "queued": queued}), 202
