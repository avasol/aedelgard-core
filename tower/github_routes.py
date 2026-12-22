"""GITHUB WAKE: the webhook door and the settings behind it (harness/github_wake.py).

    GET  /api/github/wake      door, cap, month's spend, credential state (never
                               the secret or token), what is watched, the rules
    POST /api/github/wake      {door, cap_usd, account, secret}: the Keys page.
                               A door other than "off" needs a monthly cap; the
                               webhook door needs a secret. The secret goes to
                               the sealed ring, never to settings.json.
    POST /api/github/rules     {id, then}: one rule in Routines
    GET  /api/github/life      every watched PR as GitHub reports it, with its
                               history (harness/pr_life.py); the chat page's
                               strip reads it through the pulse
    GET  /api/github/workflow  the drop-in Actions workflow (tower/static/, shipped
                               inside the Mind zip so installed bodies never 404)

    POST /api/github/webhook
        A GitHub webhook delivery. Answered only when AEDELGARD_GITHUB_WAKE is
        "webhook" and the body is fully set (404 otherwise, like an absent
        door). The X-Hub-Signature-256 header must match the raw body under
        GITHUB_WEBHOOK_SECRET (401 otherwise). Relevant events on watched PRs
        are queued; the scheduler's GitHub loop turns them into one wake.

The login gate stands aside for this one path (tower/login_routes.py): GitHub
cannot log in, and the signature is its proof. The host gate still applies, so
the public name GitHub calls must be in TOWER_ALLOWED_HOSTS.

GitHub webhook settings: payload URL https://<host>/api/github/webhook, content
type application/json, the secret, and the events Issue comments, Pull
requests, Pull request reviews, Pull request review comments, Check runs,
Releases.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from flask import Flask, Response, jsonify, request

log = logging.getLogger("aedelgard.github_routes")

PATH = "/api/github/webhook"
WORKFLOW = Path(__file__).resolve().parent / "static" / "aedelgard-checks.yml"


def register_github(app: Flask, data_root=None) -> None:
    from harness import github_wake as gw, pr_life
    if data_root is not None and gw._DATA_ROOT is None:
        gw.configure(data_root)

    @app.get("/api/github/wake")
    def github_wake_get():
        if gw._DATA_ROOT is None:
            return jsonify({"error": "This body has no data folder"}), 503
        return jsonify(gw.status())

    @app.post("/api/github/wake")
    def github_wake_post():
        if gw._DATA_ROOT is None:
            return jsonify({"error": "This body has no data folder"}), 503
        data = request.get_json(silent=True) or {}
        door = data.get("door", gw.settings()["door"])
        cap = gw._money(data["cap_usd"]) if "cap_usd" in data else gw.cap_usd()
        if door != "off" and cap is None:
            return jsonify({"error": "Set a monthly cap first. No cap, no wakes."}), 400
        secret = data.get("secret")
        if secret is not None and not isinstance(secret, str):
            return jsonify({"error": "The secret must be text."}), 400
        if door == "webhook" and not (secret or "").strip() and not gw.secret():
            return jsonify({"error": "The webhook door needs a secret, the same one you give GitHub."}), 400
        try:
            if secret is not None:
                gw.store_secret(secret.strip())
            gw.save_settings({k: v for k, v in (("door", door), ("cap_usd", data.get("cap_usd")),
                                                ("account", data.get("account")))
                              if k == "door" or k in data})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:  # noqa: BLE001 - a ring that will not open says so
            log.warning("GitHub wake settings not saved: %s", e)
            return jsonify({"error": f"Could not save: {e}"}), 500
        return jsonify(gw.status())

    @app.post("/api/github/rules")
    def github_rules_post():
        if gw._DATA_ROOT is None:
            return jsonify({"error": "This body has no data folder"}), 503
        data = request.get_json(silent=True) or {}
        try:
            gw.save_settings({"rules": {str(data.get("id")): str(data.get("then"))}})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify(gw.status())

    @app.get("/api/github/life")
    def github_life_get():
        return jsonify(pr_life.board() if gw._DATA_ROOT is not None else {"prs": []})

    @app.get("/api/github/workflow")
    def github_workflow_get():
        try:
            text = WORKFLOW.read_text(encoding="utf-8")
        except OSError:
            return jsonify({"error": "Not found"}), 404
        return Response(text, mimetype="text/yaml", headers={
            "Content-Disposition": 'attachment; filename="aedelgard-checks.yml"'})

    @app.post(PATH)
    def github_webhook():
        if gw.mode() != "webhook" or not gw.ready():
            return jsonify({"error": "Not found"}), 404
        body = request.get_data(cache=False)
        if not gw.verify(body, request.headers.get("X-Hub-Signature-256", "")):
            log.warning("GitHub webhook: bad signature from %s", (request.remote_addr or "")[:64])
            return jsonify({"error": "Bad signature"}), 401
        event = request.headers.get("X-GitHub-Event", "")
        if event == "ping":
            return jsonify({"ok": True, "pong": True})
        try:
            payload = json.loads(body.decode("utf-8"))
        except ValueError:
            return jsonify({"error": "Body is not JSON"}), 400
        payload = payload if isinstance(payload, dict) else {}
        try:
            pr_life.hear(event, payload)      # before offer: a closing PR leaves the watch there
        except Exception as e:  # noqa: BLE001 - the page's record never costs a wake
            log.warning("PR life: delivery not recorded: %s", e)
        events, closed = gw.from_webhook(event, payload,
                                         get=gw._get if gw.token() else None)
        queued = gw.offer(events, closed)
        return jsonify({"ok": True, "queued": queued}), 202
