"""Regenerate and replace the Aedelgard key (SPEC_key_regeneration.md 4.9).

    POST /api/aedk/regenerate   {"confirm": true}   new key, old one turned off
    POST /api/aedk/replace      {"key": "..."}       adopt a key regenerated elsewhere
    GET  /api/aedk/rotation                          state and times, never a key
    GET  /api/aedk/overview                          what the key panel shows (section 10)
    GET  /key                                        the Aedelgard key's own page

The two writing routes sit behind the same gate as secret reveal (loopback, same
origin, per-boot token). No response here carries a key: the new key is read
through the existing reveal route. ``tower/app.py`` is at its line ceiling, so
these live here and ``tower/next_ui.py`` registers them.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from flask import jsonify, render_template, request

from harness import key_rotation as kro
from harness import keyring as kr
from tower.keychain_routes import reveal_guard

log = logging.getLogger("aedelgard")
_LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
_OVERVIEW_TTL = 60.0     # seconds an answer from the service is reused, per key
_NO_BACKUP = {"exists": None, "uploaded_at": None, "size": None, "stale": None}


def _ask_service(dotenv: Path, key: str, broker: str) -> dict:
    """What the service says about this key: accepted or not, what it includes,
    its generation and the stored backup. Unknowns stay None; never raises."""
    import httpx
    out = {"accepted": None, "checked_at": time.time(), "tier": None, "includes": [],
           "generation": None, "backup": dict(_NO_BACKUP)}
    try:
        from harness.device_key import wire
        r = httpx.post(f"{broker.rstrip('/')}/v1/key/verify", json={"key": wire(key)}, timeout=8.0)
        if r.status_code != 200:
            return out
        body = r.json()
        out["accepted"] = bool(body.get("valid"))
    except Exception:  # noqa: BLE001 - offline is "not asked", not "refused"
        return out
    if not out["accepted"]:
        kro.note_refused(dotenv)
        return out
    kro.note_accepted(dotenv)
    out["tier"] = body.get("tier")
    out["includes"] = [str(a) for a in (body.get("aspects") or [])]
    try:
        from harness.mind_sync import MindSyncClient
        meta = MindSyncClient(broker_url=broker, aedk=key).meta()
        current = int(meta.get("current_generation") or 1)
        exists = bool(meta.get("exists"))
        out["generation"] = current
        out["backup"] = {"exists": exists,
                         "uploaded_at": meta.get("uploaded_at") if exists else None,
                         "size": meta.get("size") if exists else None,
                         "stale": exists and int(meta.get("key_generation") or 1) < current}
    except Exception as e:  # noqa: BLE001
        log.debug("key overview: backup meta not read: %s", str(e)[:120])
    return out


def register_key_routes(app, agent) -> None:
    def dotenv() -> Path:
        return Path(os.environ.get("AEDELGARD_DOTENV") or Path(__file__).resolve().parents[1] / ".env")

    def data_root() -> Path:
        mem = getattr(getattr(agent, "memory", None), "memory_dir", None)
        return Path(mem).resolve().parent if isinstance(mem, (str, Path)) else dotenv().resolve().parent

    def in_background(fn) -> None:
        def run():
            try:
                fn(dotenv(), data_root())
            except Exception as e:  # noqa: BLE001 - reported through the status route
                log.warning("key rotation background step failed: %s", str(e)[:200])
        threading.Thread(target=run, name="key-rotation", daemon=True).start()

    # A regeneration interrupted by a restart is picked up here.
    if kro.status(dotenv())["state"] in ("pending", "confirmed"):
        in_background(kro.resume)

    @app.route("/api/aedk/rotation", methods=["GET"])
    def api_aedk_rotation():
        return jsonify(kro.status(dotenv()))

    @app.route("/key")
    def aedelgard_key_page():
        return render_template("key.html")

    @app.route("/api/aedk/overview", methods=["GET"])
    def api_aedk_overview():
        key, broker = kr.aedk_and_broker(dotenv(), os.environ)
        from harness.device_key import is_device_key
        out = {"present": bool(key), "tail": key[-4:] if key else "",
               "private": is_device_key(key),
               "reveal_allowed": (request.remote_addr or "") in _LOOPBACK,
               "accepted": None, "checked_at": None, "tier": None, "includes": [],
               "generation": None, "backup": dict(_NO_BACKUP)}
        if key:
            kept = app.config.get("AEDK_OVERVIEW")
            fresh = request.args.get("fresh") or not kept or kept[0] != key \
                or time.time() - kept[1]["checked_at"] > _OVERVIEW_TTL
            if fresh:
                kept = (key, _ask_service(dotenv(), key, broker))
                # an answer is worth keeping only if the service actually gave one
                app.config["AEDK_OVERVIEW"] = kept if kept[1]["accepted"] is not None else None
            out.update(kept[1])
        out["rotation"] = kro.status(dotenv())
        resp = jsonify(out)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/api/aedk/regenerate", methods=["POST"])
    def api_aedk_regenerate():
        denied = reveal_guard(app)
        if denied is not None:
            return denied
        if (request.get_json(silent=True) or {}).get("confirm") is not True:
            return jsonify({"error": "Confirm that the old key may be turned off."}), 400
        if not kr.aedk_and_broker(dotenv(), os.environ)[0]:
            return jsonify({"error": "No Aedelgard key is attached to this Body."}), 403
        if kro.status(dotenv())["state"] == "pending":
            return jsonify({"error": "A regeneration is already in progress."}), 409
        try:
            out = kro.regenerate(dotenv(), data_root())
        except kro.RotationError as e:
            return jsonify({"error": str(e), "stage": e.stage}), 502
        in_background(kro.finish_backup)
        log.info("aedelgard key regenerated (generation %s)", out.get("generation"))
        return jsonify({**out, "backup": "started"})

    @app.route("/api/aedk/replace", methods=["POST"])
    def api_aedk_replace():
        denied = reveal_guard(app)
        if denied is not None:
            return denied
        key = (request.get_json(silent=True) or {}).get("key")
        try:
            out = kro.replace(dotenv(), data_root(), key if isinstance(key, str) else "")
        except kro.KeyNotAccepted as e:
            return jsonify({"error": str(e)}), 400
        except kro.DifferentMind as e:
            return jsonify({"error": str(e) + " Use the Backup page to connect it.",
                            "different_mind": True}), 409
        except kro.RotationError as e:
            return jsonify({"error": str(e), "stage": e.stage}), 502
        log.info("aedelgard key replaced")
        return jsonify(out)
