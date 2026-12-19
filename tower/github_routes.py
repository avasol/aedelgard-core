"""GITHUB WAKE, the webhook door (harness/github_wake.py).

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
requests, Pull request reviews, Pull request review comments, Check runs.
"""
from __future__ import annotations

import json
import logging

from flask import Flask, jsonify, request

log = logging.getLogger("aedelgard.github_routes")

PATH = "/api/github/webhook"


def register_github(app: Flask) -> None:

    @app.post(PATH)
    def github_webhook():
        from harness import github_wake as gw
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
        events, closed = gw.from_webhook(event, payload if isinstance(payload, dict) else {})
        queued = gw.offer(events, closed)
        return jsonify({"ok": True, "queued": queued}), 202
