"""A small in-process stand-in for the service's key and backup routes.

It follows aedelgard-service docs/SPEC_key_rotation.md closely enough for the
Body's acceptance tests (tests/test_key_regeneration.py): session mint, rotate,
confirm, the sealed mind and keyring with their generation, and a request log so
a test can prove what was and was not sent. Every key here is made up.
"""
from __future__ import annotations

import hashlib
import threading
import time

from flask import Flask, jsonify, request
from werkzeug.serving import make_server

REFUSED = {"error": "invalid registration key"}


class FakeBroker:
    def __init__(self):
        self.keys: dict[str, dict] = {}       # raw key -> {tenant, state, expires}
        self.tenants: dict[str, dict] = {}    # tenant -> {generation, mind, mind_prev, keyring}
        self.tokens: dict[str, str] = {}      # device token -> tenant
        self.log: list[dict] = []             # every request: method, path, body, headers
        self.faults: set[str] = set()
        self.aspects = ["mind_sync", "keyring", "passage", "a_future_feature"]
        self._n = 0
        self._server = None
        self._thread = None
        self.app = self._build()

    # ── test-side helpers ────────────────────────────────────────────────
    def add_tenant(self, tenant: str, key: str) -> None:
        self.tenants[tenant] = {"generation": 1, "mind": None, "mind_prev": None,
                                "keyring": None}
        self.keys[key] = {"tenant": tenant, "state": "active", "expires": 0}

    def accepts(self, key: str) -> bool:
        """As the Body presents it: a device-made key goes as its token."""
        from harness.device_key import wire
        return self._tenant_of(wire(key)) is not None

    def pending_keys(self) -> list[str]:
        return [k for k, r in self.keys.items() if r["state"] == "pending"]

    def expire_pending(self) -> None:
        for r in self.keys.values():
            if r["state"] == "pending":
                r["expires"] = time.time() - 1

    def rotate_elsewhere(self, key: str) -> str:
        """Another machine regenerates: returns the new active key."""
        tenant = self._tenant_of(key)
        new = self._mint(tenant)
        self._activate(new)
        return new

    def store_mind(self, tenant: str, blob: bytes, mind_id: str, generation=None) -> None:
        t = self.tenants[tenant]
        t["mind"] = {"blob": blob, "mind_id": mind_id,
                     "gen": generation or t["generation"], "at": int(time.time())}

    def sent(self, needle: str) -> bool:
        """Did this string cross the wire in any body, header or path?"""
        raw = needle.encode()
        for e in self.log:
            if raw in e["body"] or needle in e["path"]:
                return True
            if any(needle in v for v in e["headers"].values()):
                return True
        return False

    def paths(self, method: str | None = None) -> list[str]:
        return [e["path"] for e in self.log if method is None or e["method"] == method]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_port}"

    def start(self) -> "FakeBroker":
        self._server = make_server("127.0.0.1", 0, self.app, threaded=True)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._thread.join(timeout=5)

    # ── internals ────────────────────────────────────────────────────────
    def _tenant_of(self, key: str):
        r = self.keys.get(key)
        if not r or r["state"] != "active":
            return None
        return r["tenant"]

    def _mint(self, tenant: str, supplied: str | None = None) -> str:
        self._n += 1
        new = supplied or f"aedk_made_up_{self._n:02d}_" + "n" * 24
        for r in self.keys.values():
            if r["tenant"] == tenant and r["state"] == "pending":
                r["state"] = "revoked"
        self.keys[new] = {"tenant": tenant, "state": "pending",
                          "expires": time.time() + 900}
        return new

    def _activate(self, key: str) -> int:
        tenant = self.keys[key]["tenant"]
        revoked = 0
        for k, r in self.keys.items():
            if r["tenant"] == tenant and k != key and r["state"] != "revoked":
                r["state"] = "revoked"
                revoked += 1
        self.keys[key]["state"] = "active"
        self.tokens = {t: ten for t, ten in self.tokens.items() if ten != tenant}
        self.tenants[tenant]["generation"] += 1
        return revoked

    def _token(self, tenant: str) -> str:
        self._n += 1
        tok = f"tok-{self._n}"
        self.tokens[tok] = tenant
        return tok

    def _authed(self):
        auth = request.headers.get("Authorization", "")
        return self.tokens.get(auth[7:].strip()) if auth.startswith("Bearer ") else None

    def _meta(self, tenant: str, kind: str) -> dict:
        t = self.tenants[tenant]
        out = {"exists": False, "current_generation": t["generation"]}
        rec = t[kind]
        if rec:
            out.update(exists=True, size=len(rec["blob"]),
                       sha256=hashlib.sha256(rec["blob"]).hexdigest(),
                       uploaded_at=rec["at"], format=rec["blob"][:8].decode("ascii", "replace"),
                       has_previous=bool(t.get(kind + "_prev")),
                       key_generation=rec["gen"])
            if rec.get("mind_id"):
                out["mind_id"] = rec["mind_id"]
        return out

    def _put(self, tenant: str, kind: str, blob: bytes, mind_id=None) -> dict:
        t = self.tenants[tenant]
        cur = t[kind]
        if cur and cur["gen"] < t["generation"]:
            t[kind + "_prev"] = None
        elif cur:
            t[kind + "_prev"] = cur
        t[kind] = {"blob": blob, "mind_id": mind_id, "gen": t["generation"],
                   "at": int(time.time())}
        return self._meta(tenant, kind)

    def _build(self) -> Flask:
        app = Flask("fake-broker")
        me = self

        @app.before_request
        def _log():
            me.log.append({"method": request.method, "path": request.full_path.rstrip("?"),
                           "body": request.get_data(cache=True),
                           "headers": {k: v for k, v in request.headers.items()}})

        @app.post("/v1/sessions")
        def sessions():
            b = request.get_json(silent=True) or {}
            tenant = me._tenant_of(b.get("registration_key", ""))
            if not tenant or not b.get("device_fingerprint"):
                return jsonify(REFUSED), 401
            return jsonify(device_token=me._token(tenant), ttl_seconds=3600, tenant_id=tenant)

        @app.post("/v1/key/verify")
        def verify():
            b = request.get_json(silent=True) or {}
            if "verify_down" in me.faults:
                return jsonify(error="unavailable"), 503
            if not me._tenant_of(b.get("key", "")):
                return jsonify(valid=False)
            return jsonify(valid=True, tier="founding", aspects=list(me.aspects))

        @app.post("/v1/key/rotate")
        def rotate():
            b = request.get_json(silent=True) or {}
            tenant = me._tenant_of(b.get("registration_key", ""))
            if not tenant:
                return jsonify(REFUSED), 401
            # A service that takes device-made keys registers the token it is
            # given; "no_device_keys" stands for one that predates them.
            supplied = None if "no_device_keys" in me.faults else b.get("new_registration_key")
            if supplied and "collide_once" in me.faults:
                me.faults.discard("collide_once")
                return jsonify(error="that token cannot be registered; make a new one"), 409
            new = me._mint(tenant, supplied)
            if "rotate_reply_lost" in me.faults:
                return jsonify(error="upstream reset"), 500
            if supplied:
                return jsonify(status="pending", supplied=True,
                               generation=me.tenants[tenant]["generation"] + 1, expires_in=900)
            return jsonify(status="pending", registration_key=new,
                           generation=me.tenants[tenant]["generation"] + 1, expires_in=900)

        @app.post("/v1/key/rotate/confirm")
        def confirm():
            if "confirm_down" in me.faults:
                return jsonify(error="unavailable"), 503
            b = request.get_json(silent=True) or {}
            key = b.get("registration_key", "")
            r = me.keys.get(key)
            if not r or r["state"] == "revoked":
                return jsonify(REFUSED), 401
            if r["state"] == "pending" and r["expires"] < time.time():
                return jsonify(REFUSED), 401
            already = r["state"] == "active"
            revoked = 0 if already else me._activate(key)
            if "confirm_reply_lost" in me.faults:
                me.faults.discard("confirm_reply_lost")
                return jsonify(error="upstream reset"), 500
            tenant = r["tenant"]
            return jsonify(status="rotated", generation=me.tenants[tenant]["generation"],
                           old_keys_revoked=revoked, sessions_revoked=True,
                           sealed_blobs="untouched", already=already,
                           device_token=me._token(tenant), ttl_seconds=3600)

        def _blob_routes(kind: str, down_fault: str):
            def put():
                tenant = me._authed()
                if not tenant:
                    return jsonify(error="invalid or expired device token"), 401
                if down_fault in me.faults:
                    return jsonify(error="unavailable"), 503
                return jsonify(status="sealed and stored",
                               **me._put(tenant, kind, request.get_data(),
                                         request.headers.get("X-Mind-Id")))

            def get():
                tenant = me._authed()
                if not tenant:
                    return jsonify(error="invalid or expired device token"), 401
                which = kind + "_prev" if request.args.get("which") == "prev" else kind
                rec = me.tenants[tenant].get(which)
                if not rec:
                    return jsonify(error="nothing stored"), 404
                return app.response_class(rec["blob"], mimetype="application/octet-stream")

            def meta():
                tenant = me._authed()
                if not tenant:
                    return jsonify(error="invalid or expired device token"), 401
                return jsonify(**me._meta(tenant, kind))

            app.add_url_rule(f"/v1/sync/{kind}", f"{kind}_put", put, methods=["POST"])
            app.add_url_rule(f"/v1/sync/{kind}", f"{kind}_get", get, methods=["GET"])
            app.add_url_rule(f"/v1/sync/{kind}/meta", f"{kind}_meta", meta, methods=["GET"])

        _blob_routes("mind", "mind_upload_down")
        _blob_routes("keyring", "keyring_upload_down")
        return app
