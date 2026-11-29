"""THE KEYCHAIN'S ROUTES (harness/keychain.py) — Keys & Repos under the gear.

    GET    /api/keychain                          masked state, never a secret
    POST   /api/keychain/image-order              {"order": [...]}: which image
                                                  backend is tried first
    POST   /api/keychain/reveal                   {"kind", "id"}: one secret, to
                                                  this machine only, never cached
    POST   /api/keychain/github/<account>/test    asks GitHub, never a model
    POST   /api/keychain/repos/<slug>/account     {"account"}: rebind a repo
    DELETE /api/keychain/repos/<slug>             unregister it; files stay

Reveal is a POST so the origin gate stands in front of it. Deleting a key and
replacing a token use the existing /api/keys routes. ``tower/app.py`` is at its
line ceiling, so these live here and ``register_next_ui`` registers them once.
"""
from __future__ import annotations

import hmac
import ipaddress
import logging
import os
import secrets
from pathlib import Path

from flask import has_request_context, jsonify, request

from harness import image_backends
from harness import keychain
from harness import keyring as kr
from harness import repos as repos_mod

log = logging.getLogger("aedelgard")
_LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
REVEAL_HEADER = "X-Aedelgard-Reveal-Token"
APPROVAL_HEADER = "X-Aedelgard-Approval-Token"

# TOWER_HOST values that still mean "this machine only"; anything else (0.0.0.0,
# a LAN IP, a hostname) means the operator deliberately exposed the Tower to the
# private network, and so may settle approvals from that private network.
_LOOPBACK_HOSTS = ("", "127.0.0.1", "localhost", "::1")

# CGNAT / Tailscale: not RFC 1918 and not ``is_private``, but it is the
# operator's own overlay network, never a public routable address.
_CGNAT = ipaddress.ip_network("100.64.0.0/10")

# Blocks that ``ipaddress.is_private`` still calls "private" but which are *not*
# a home/office LAN: IANA special-purpose, documentation, benchmark and
# reserved space. 192.0.2.55 is a documentation address that any public page
# could be reached at, so it must never count as "the operator's own network".
_NEVER_LAN = tuple(
    ipaddress.ip_network(net) for net in (
        "0.0.0.0/8",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "240.0.0.0/4",
        "255.255.255.255/32",
        "::/128",
        "100::/64",
        "2001:2::/48",
        "2001:db8::/32",
        "64:ff9b::/96",
    )
)


def _tower_exposed_off_loopback() -> bool:
    """True when the operator explicitly bound Tower beyond this machine."""
    if os.environ.get("TOWER_HOST", "").strip().lower() not in _LOOPBACK_HOSTS:
        return True
    return bool(os.environ.get("TOWER_ALLOWED_HOSTS", "").strip())


def _approval_addr_allowed(addr: str) -> bool:
    """May an approval come from ``addr``?

    Loopback always may. When Tower is exposed off-loopback, a private RFC 1918
    / ULA address (or a CGNAT/Tailscale one) may too — the operator is on the
    same LAN and still has to present the per-boot approval token. A public
    routable address never may, and neither may anything unparseable.
    """
    text = (addr or "").strip()
    if not text:
        return False
    if text in _LOOPBACK:
        return True
    if not _tower_exposed_off_loopback():
        return False
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    # ::ffff:10.0.3.219 style addresses stand for their IPv4 self.
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    if any(ip.version == net.version and ip in net for net in _NEVER_LAN):
        return False
    return bool(ip.is_private or ip in _CGNAT)


# Pages that host the key-reveal UI, and only those pages, receive the token.
REVEAL_PATHS = frozenset({"/", "/chat", "/keys", "/key"})

# Pages that host the approval cards, and only those pages, receive the token.
# Least privilege: a reveal token must never settle an approval, and an approval
# token must never reveal a key. They are minted separately, per boot.
APPROVAL_PATHS = frozenset({"/", "/chat"})

# Baseline browser hardening for every Tower response. The Tower's pages carry
# inline scripts and styles of their own (chat.html, the pages' <style> blocks),
# so 'unsafe-inline' stays; the browser-side XSS surface is closed elsewhere by
# escaping (see tower/static) rather than by breaking the pages here.
BASELINE_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "connect-src 'self'; "
    "font-src 'self' data:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'self'; "
    "form-action 'self'"
)
BASELINE_HEADERS = {
    "Content-Security-Policy": BASELINE_CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


def reveal_guard(app):
    """Gate secret-reveal endpoints: loopback, same-origin, per-boot UI token."""
    if (request.remote_addr or "") not in _LOOPBACK:
        return jsonify({"error": "Secrets are shown on this machine only."}), 403
    site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
    if site in ("cross-site", "same-site"):
        return jsonify({"error": "Refused: this request came from another website."}), 403
    expected = app.config.get("REVEAL_TOKEN") or ""
    got = (request.headers.get(REVEAL_HEADER) or "").strip()
    if not expected or not got:
        return jsonify({"error": "Reveal requires an interactive Tower session."}), 403
    # compare_digest only accepts ASCII str; non-ASCII headers must 403, not raise.
    if not hmac.compare_digest(got.encode("utf-8"), str(expected).encode("utf-8")):
        return jsonify({"error": "Reveal requires an interactive Tower session."}), 403
    return None


def approval_token_valid(app) -> bool:
    """True only when this request carries the per-boot approval token.

    ``compare_digest`` is given UTF-8 bytes so a non-ASCII header is a quiet
    mismatch, never a 500. The reveal token is a different secret and fails.
    """
    expected = app.config.get("APPROVAL_TOKEN") or ""
    got = (request.headers.get(APPROVAL_HEADER) or "").strip()
    if not expected or not got:
        return False
    return hmac.compare_digest(got.encode("utf-8"), str(expected).encode("utf-8"))


def approval_guard(app):
    """Gate approval verdicts: loopback or private LAN, same-origin, token.

    An approval allows a destructive command to run, so it is at least as
    guarded as a secret reveal: only this machine or — when the operator has
    explicitly exposed Tower to the private network — a browser on that same
    private network, only a same-origin browser, and only with the token
    embedded in the chat pages. A public address is never allowed.
    """
    if not _approval_addr_allowed(request.remote_addr or ""):
        return jsonify({"error": "Approvals are given on this machine only."}), 403
    site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
    if site in ("cross-site", "same-site"):
        return jsonify({"error": "Refused: this request came from another website."}), 403
    if not approval_token_valid(app):
        return jsonify({"error": "Approval requires an interactive Tower session."}), 403
    return None


def register_keychain(app, agent) -> None:
    app.config.setdefault("REVEAL_TOKEN", secrets.token_urlsafe(24))
    # A fresh secret, never derived from REVEAL_TOKEN: a token that reveals a
    # key can never also settle a destructive approval (least privilege).
    app.config.setdefault("APPROVAL_TOKEN", secrets.token_urlsafe(24))
    while app.config["APPROVAL_TOKEN"] == app.config.get("REVEAL_TOKEN"):
        app.config["APPROVAL_TOKEN"] = secrets.token_urlsafe(24)

    @app.context_processor
    def _inject_reveal_token():
        """Hand the per-boot token to the pages that reveal keys, and to no
        other page: a template with no use for it must not be able to leak it.
        """
        path = request.path if has_request_context() else ""
        if path in REVEAL_PATHS:
            return {"reveal_token": app.config["REVEAL_TOKEN"]}
        return {"reveal_token": ""}

    @app.context_processor
    def _inject_approval_token():
        """Embed the approval token on the chat pages only; every other page
        gets an empty string, so a template without approval cards cannot
        leak the token that settles them."""
        path = request.path if has_request_context() else ""
        if path in APPROVAL_PATHS:
            return {"approval_token": app.config["APPROVAL_TOKEN"]}
        return {"approval_token": ""}

    @app.before_request
    def _approval_gate():
        """Every POST /api/approval/* passes the approval guard first. This is
        the only place an explicit allow can come from; a refusal leaves the
        waiting gate untouched (fail-closed)."""
        if request.method == "POST" and request.path.startswith("/api/approval/"):
            return approval_guard(app)
        return None

    @app.after_request
    def _baseline_security_headers(resp):
        """Every response leaves the Tower with the baseline headers; a route
        that already set one (setdefault) keeps its own, stricter value."""
        for name, value in BASELINE_HEADERS.items():
            resp.headers.setdefault(name, value)
        return resp

    def dotenv() -> Path:
        return Path(os.environ.get("AEDELGARD_DOTENV") or Path(__file__).resolve().parents[1] / ".env")

    def data_root() -> Path:
        mem = getattr(getattr(agent, "memory", None), "memory_dir", None)
        return Path(mem).resolve().parent if isinstance(mem, (str, Path)) else dotenv().resolve().parent

    def here() -> bool:
        return (request.remote_addr or "") in _LOOPBACK

    @app.route("/api/keychain", methods=["GET"])
    def api_keychain():
        try:
            st = keychain.state(dotenv(), data_root())
        except (ValueError, OSError) as e:
            return jsonify({"error": str(e)}), 400
        labels = {k["slot"]: k["label"] for k in st["brains"] + st["capabilities"] if k["has_key"]}
        return jsonify({**st, "reveal_allowed": here(),
                        "image_backends": image_backends.state(data_root(), labels, os.environ)})

    @app.route("/api/keychain/image-order", methods=["POST"])
    def api_keychain_image_order():
        try:
            order = image_backends.save_order(data_root(), (request.get_json(silent=True) or {}).get("order"))
        except (ValueError, OSError) as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"order": order})

    @app.route("/api/keychain/reveal", methods=["POST"])
    def api_keychain_reveal():
        denied = reveal_guard(app)
        if denied is not None:
            return denied
        body = request.get_json(silent=True) or {}
        kind, ident = body.get("kind"), body.get("id") or ""
        if kind not in ("slot", "github", "aedk"):
            return jsonify({"error": "Say which secret: slot, github or aedk."}), 400
        try:
            value = keychain.secret(dotenv(), kind, str(ident))
        except (ValueError, OSError) as e:
            return jsonify({"error": str(e)}), 400
        if not value:
            return jsonify({"error": "No such secret on this body."}), 404
        log.info("keychain: revealed %s %s", kind, ident)
        resp = jsonify({"kind": kind, "id": ident, "value": value})
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Pragma"] = "no-cache"
        return resp

    @app.route("/api/keychain/github/<account>/test", methods=["POST"])
    def api_keychain_github_test(account):
        try:
            result = keychain.test_account(dotenv(), data_root(), account)
        except (ValueError, OSError) as e:
            return jsonify({"error": str(e)}), 400
        if result is None:
            return jsonify({"error": f"No GitHub account named {account}."}), 404
        return jsonify(result)

    @app.route("/api/keychain/repos/<path:slug>/account", methods=["POST"])
    def api_keychain_repo_account(slug):
        account = ((request.get_json(silent=True) or {}).get("account") or "").strip()
        ring, _ = keychain.load_ring(dotenv())
        if account not in kr.github_accounts(ring)["accounts"]:
            return jsonify({"error": f"No GitHub account named {account}."}), 404
        try:
            rec = repos_mod.set_repo_account(data_root(), slug, account)
        except ValueError:
            return jsonify({"error": f"No registered repository named {slug}."}), 404
        return jsonify(rec)

    @app.route("/api/keychain/repos/<path:slug>", methods=["DELETE"])
    def api_keychain_repo_remove(slug):
        if not repos_mod.remove_repo(data_root(), slug):
            return jsonify({"error": f"No registered repository named {slug}."}), 404
        return jsonify({"removed": slug})
