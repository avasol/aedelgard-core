"""THE LOCKED DOOR: a password for the Tower whenever it is reached off-host.

    GET  /login    the password form
    POST /login    {password, next}  sets the login cookie, then goes to next
    POST /logout   clears it
    GET  /api/tower/password   where the password comes from: env, generated or none
    POST /api/tower/password   {password}  set TOWER_PASSWORD in the .env (the Keys page;
                               this machine only, behind the reveal guard)

The Tower binds to 127.0.0.1 by default, and a browser on this machine still
walks straight in: a request needs no login when BOTH the peer address and the
Host it asked for are loopback (an SSH tunnel looks exactly like that). Anything
else, such as a LAN browser at TOWER_HOST=0.0.0.0, a reverse proxy on this
machine serving another name, or a Docker port mapping, must log in first.

The password is TOWER_PASSWORD when set. Otherwise one is generated once and
kept in ``tower_password`` beside the .env (mode 0600), and the log names that
file. The cookie is an HMAC of the password, so it survives a restart and a new
password ends every old login.

The Edge desk widget is not asked: /api/edge/* stands aside for a valid
X-Edge-Token, and signed /api/edge/file/ links carry their own proof, exactly as
the origin gate already treats them. Discord runs in-process and never comes
through here. A login is not TLS: over plain HTTP the password crosses the wire
in the clear, so the exposure strip still warns (tower/exposure_routes.py).
"""
from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import logging
import os
import secrets
import time
from pathlib import Path

from flask import Response, jsonify, redirect, request

log = logging.getLogger("aedelgard.tower")

COOKIE = "tower_login"
_COOKIE_DAYS = 30
_LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1"}
_MAX_FAILS = 5          # wrong passwords per peer ...
_FAIL_WINDOW = 600      # ... within this many seconds, then 429 until it passes
_MIN_LEN = 12


def _is_loopback_peer(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address((addr or "").strip())
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def needs_login(host_header: str, remote_addr: str) -> bool:
    """True unless both the peer and the Host it named are this machine."""
    from tower.app import host_name
    return not (_is_loopback_peer(remote_addr) and host_name(host_header) in _LOOPBACK_NAMES)


def _dotenv() -> Path:
    return Path(os.environ.get("AEDELGARD_DOTENV") or str(Path(__file__).resolve().parents[1] / ".env"))


def password_file() -> Path:
    return _dotenv().resolve().parent / "tower_password"


def password_source() -> str:
    if os.environ.get("TOWER_PASSWORD", "").strip():
        return "env"
    return "generated" if password_file().is_file() else "none"


def tower_password() -> str:
    """TOWER_PASSWORD, else the generated one on disk, made on first need."""
    env = os.environ.get("TOWER_PASSWORD", "").strip()
    if env:
        return env
    path = password_file()
    try:
        saved = path.read_text(encoding="utf-8").strip()
        if saved:
            return saved
    except OSError:
        pass
    new = secrets.token_urlsafe(18)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(new + "\n")
    log.warning("Tower login: no TOWER_PASSWORD set, generated one in %s", path)
    return new


def _cookie_value(password: str) -> str:
    return hmac.new(password.encode("utf-8"), b"aedelgard-tower-login-v1", hashlib.sha256).hexdigest()


def _logged_in() -> bool:
    expected = _cookie_value(tower_password())   # first, so the password file exists to log in with
    got = request.cookies.get(COOKIE, "")
    return bool(got) and hmac.compare_digest(got.encode("utf-8"), expected.encode("utf-8"))


def _edge_exempt(app) -> bool:
    if not request.path.startswith("/api/edge/"):
        return False
    if request.method == "OPTIONS" or request.path.startswith("/api/edge/file/"):
        return True   # preflight carries no headers; file links are signed
    edge = getattr(app, "edge", None)
    return edge is not None and edge.token_valid(request.headers.get("X-Edge-Token", ""))


def _safe_next(target: str) -> str:
    target = (target or "").strip()
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    return target


_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Aedelgard Tower</title>
<style>body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:#16130f;color:#f3ead8;font:15px system-ui,sans-serif}}
form{{width:min(340px,90vw);display:flex;flex-direction:column;gap:12px}}
input,button{{font:inherit;padding:9px 11px;border-radius:7px;border:1px solid #5a4d3a;background:#211c16;color:inherit}}
button{{cursor:pointer;background:#3a3024}}.err{{color:#e07a6a}}small{{color:#a89a82;line-height:1.45}}</style>
</head><body><form method="post" action="/login">
<b>This Tower asks for its password.</b>{error}
<input type="password" name="password" autocomplete="current-password" autofocus required aria-label="Password">
<input type="hidden" name="next" value="{next}">
<button type="submit">Open the Tower</button>
<small>It is TOWER_PASSWORD in the body's .env, or the generated one in the
<code>tower_password</code> file beside it.</small>
</form></body></html>"""


def _page(next_path: str, error: str = "", status: int = 200) -> Response:
    err = f'<span class="err">{html.escape(error)}</span>' if error else ""
    body = _PAGE.format(error=err, next=html.escape(_safe_next(next_path), quote=True))
    resp = Response(body, status=status, mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


def register_login(app) -> None:
    fails: dict[str, list[float]] = {}

    @app.before_request
    def _login_gate():
        # /api/github/webhook proves itself with its signature (tower/github_routes.py),
        # /api/azure/webhook with its Basic authentication (tower/azure_routes.py).
        if request.path in ("/login", "/logout", "/api/github/webhook", "/api/azure/webhook") or _edge_exempt(app):
            return None
        if not needs_login(request.host, request.remote_addr or ""):
            return None
        if _logged_in():
            return None
        if request.path.startswith("/api/") or request.method != "GET":
            return jsonify({"error": "Log in to this Tower first.", "login": "/login"}), 401
        nxt = request.full_path if request.query_string else request.path
        return redirect("/login?next=" + _quote(nxt))

    @app.get("/login")
    def login_page():
        return _page(request.args.get("next", "/"))

    @app.post("/login")
    def login_submit():
        peer = request.remote_addr or ""
        now = time.time()
        recent = [t for t in fails.get(peer, []) if now - t < _FAIL_WINDOW]
        fails[peer] = recent
        nxt = request.form.get("next", "/")
        if len(recent) >= _MAX_FAILS:
            return _page(nxt, "Too many wrong passwords. Wait ten minutes.", 429)
        given = request.form.get("password", "")
        if not hmac.compare_digest(given.encode("utf-8"), tower_password().encode("utf-8")):
            recent.append(now)
            log.warning("Tower login: wrong password from %s", peer[:64])
            return _page(nxt, "That is not the password.", 401)
        fails.pop(peer, None)
        resp = redirect(_safe_next(nxt))
        resp.set_cookie(COOKIE, _cookie_value(tower_password()), max_age=_COOKIE_DAYS * 86400,
                        httponly=True, samesite="Strict", secure=request.is_secure)
        return resp

    @app.get("/api/tower/password")
    def tower_password_status():
        return jsonify({"source": password_source(), "min_length": _MIN_LEN})

    @app.post("/api/tower/password")
    def tower_password_set():
        """Set the Tower password from the Keys page. Same guard as revealing a
        key: this machine, same origin, the per-boot token. Every login made
        with the old password ends, because the cookie is an HMAC of it."""
        from tower.keychain_routes import reveal_guard
        refused = reveal_guard(app)
        if refused is not None:
            return refused
        new = str((request.get_json(silent=True) or {}).get("password") or "")
        if any(c.isspace() or c in "#'\"\\" or ord(c) < 32 for c in new):
            # the .env keeps it unquoted: no spaces, #, quotes or backslashes
            return jsonify({"error": "No spaces, #, quotes or backslashes."}), 400
        if len(new) < _MIN_LEN:
            return jsonify({"error": f"Use at least {_MIN_LEN} characters."}), 400
        from harness.boot_healing import _upsert_env_file
        _upsert_env_file(_dotenv(), {"TOWER_PASSWORD": new})
        os.environ["TOWER_PASSWORD"] = new
        log.warning("Tower login: password set from the Keys page")
        return jsonify({"status": "ok", "source": "env"})

    @app.post("/logout")
    def logout():
        resp = redirect("/login")
        resp.delete_cookie(COOKIE)
        return resp


def _quote(path: str) -> str:
    from urllib.parse import quote
    return quote(path, safe="/")
