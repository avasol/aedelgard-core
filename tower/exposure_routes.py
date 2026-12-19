"""THE OPEN DOOR: tell the operator when this Tower is reachable off-host.

    GET /api/tower/exposure   how the browser reached this Tower, and whether
                              that path is plain HTTP from beyond this machine

It binds to 127.0.0.1 by default (main.py;
the desktop launcher forces it, packaging/common/body_launch.py), and an
operator can open it to a network on purpose with TOWER_HOST / TOWER_ALLOWED_HOSTS.
That stays allowed. What this adds is that the page then SAYS so: when the
browser came in under a name that is not loopback and the connection is not
TLS, the login (tower/login_routes.py) and everything after it cross the
network in the clear, so anyone on the path can read them.

TLS is read from the request itself, or from X-Forwarded-Proto only when the
proxy that sent it sits on this machine (a loopback peer); a header from
anywhere else proves nothing. Nothing here changes what the Tower answers.
"""
from __future__ import annotations

import os

from flask import jsonify, request

_LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1"}
_LOOPBACK_PEERS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}


def exposure(host_header: str, remote_addr: str, is_secure: bool, forwarded_proto: str = "") -> dict:
    from tower.app import host_name
    from tower.login_routes import needs_login
    name = host_name(host_header)
    bind = os.environ.get("TOWER_HOST", "").strip() or "127.0.0.1"
    tls = bool(is_secure) or (
        (remote_addr or "") in _LOOPBACK_PEERS
        and (forwarded_proto or "").split(",")[0].strip().lower() == "https")
    off_host = name not in _LOOPBACK_NAMES
    return {"reached_as": name, "bind": bind, "off_host": off_host, "tls": tls,
            "auth": needs_login(host_header, remote_addr),   # tower/login_routes.py
            "warn": off_host and not tls}


def register_exposure(app) -> None:
    @app.get("/api/tower/exposure")
    def tower_exposure():
        return jsonify(exposure(request.host, request.remote_addr or "", request.is_secure,
                                request.headers.get("X-Forwarded-Proto", "")))
