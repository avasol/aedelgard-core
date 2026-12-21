"""Keys: the key ring's state, adding, activating, GitHub accounts, removing, testing; the Aedelgard key.

Moved out of ``tower/app.py::create_tower`` unchanged; ``create_tower`` calls the
register functions below and hands each the helpers it reads.
"""
import logging
import os
from pathlib import Path

from flask import jsonify, request

log = logging.getLogger("aedelgard.tower")


def register_keys_state(
        app, *, _stored_brain_defect, _data_root, _dotenv_path, _aedk_and_broker, _uses_local_ring,
        _ring_load):
    """The key ring's state."""
    @app.route("/api/keys", methods=["GET"])
    def api_keys_state():
        from harness import keyring as kr
        import os
        from harness import capabilities, extensions
        aedk, broker = _aedk_and_broker()
        manifest = kr.fetch_manifest(broker, _dotenv_path()) if not _uses_local_ring(aedk) else kr.complete_manifest(dict(kr._FALLBACK_MANIFEST), _dotenv_path())
        # §13.4: the hardcoded capability list is retired — the set of capability
        # slots is the union of the enabled extensions' declarations plus whatever
        # is already in the ring. Never advertise a broker's capability list.
        manifest = dict(manifest)
        manifest["capability_keys"] = []
        slots = {}
        err = None
        try:
            slots = kr.masked(_ring_load(aedk))
        except (ValueError, OSError) as e:
            err = str(e)
        active = None
        if not err:
            try:
                active = kr.active_brain(_ring_load(aedk))
            except ValueError:
                pass
        from harness import key_health
        from harness import ground
        g = ground.detect()
        if g is None:
            ground_section = []
        else:
            ok, note, _ids = ground.bedrock_ready(g["region"])
            ground_section = [{"slot": "bedrock", "cloud": "aws",
                               "region": g["region"], "ready": ok, "note": note}]
        return jsonify({
            "triage": _stored_brain_defect(),
            "health": key_health.load(Path(_dotenv_path()).parent),
            "ground": ground_section,
            "aedk_present": bool(aedk),
            "aedk_tail": aedk[-4:] if len(aedk) >= 12 else "",
            "aedk_prefix": next((p for p in ("aedkp_", "grk_") if aedk.startswith(p)), "aedk_") if aedk else "",
            "thinking": os.environ.get("AGENT_PROVIDER", "aedelgard"),
            "active": active or ("unconfigured" if _uses_local_ring(aedk) else "aedelgard"),
            "local_only": not bool(aedk),
            "local_keyring": _uses_local_ring(aedk),
            "manifest": manifest,
            "capabilities": capabilities.capability_cards(extensions.discover(_data_root()), slots),
            "slots": slots,
            "error": err,
        })


def register_keys_add(
        app, *, _data_root, _dotenv_path, _aedk_and_broker, _uses_local_ring, _ring_load,
        _ring_save, _ring_config, _ring_push, _local_keys_consented, _validate_endpoint_slot,
        _validate_brain_key):
    """Add a key."""
    def _validate_capability_key(slot: str, key: str) -> str | None:
        """Live-validate a capability key. Same discipline as the brain keys:
        fail-CLOSED on explicit rejection, fail-OPEN on network silence."""
        import httpx
        from harness import key_health
        try:
            if slot == "elevenlabs":
                r = httpx.get("https://api.elevenlabs.io/v1/user",
                              headers={"xi-api-key": key}, timeout=10.0)
                if r.status_code in (401, 403) and not key_health.permission_only(r):
                    return ("ElevenLabs rejected that key (invalid or revoked). "
                            "Check it at elevenlabs.io → Profile → API keys.")
            elif slot == "firecrawl":
                r = httpx.get("https://api.firecrawl.dev/v1/team/credit-usage",
                              headers={"Authorization": f"Bearer {key}"}, timeout=10.0)
                if r.status_code in (401, 403):
                    return ("Firecrawl rejected that key (invalid or revoked). "
                            "Check it at firecrawl.dev → Dashboard → API Keys.")
            elif slot == "tavily":
                r = httpx.post("https://api.tavily.com/search",
                               json={"api_key": key, "query": "ping"}, timeout=10.0)
                if r.status_code in (401, 403):
                    return ("Tavily rejected that key (invalid or revoked). "
                            "Check it at app.tavily.com → API Keys.")
            elif slot == "discord":
                r = httpx.get("https://discord.com/api/v10/users/@me",
                              headers={"Authorization": f"Bot {key}"}, timeout=10.0)
                if r.status_code in (401, 403):
                    return ("Discord rejected that Bot token (invalid or revoked). "
                            "Check it at discord.com/developers/applications.")
        except Exception as e:
            log.warning(f"capability key validation skipped (network): {e}")
        return None

    @app.route("/api/keys", methods=["POST"])
    def api_keys_add():
        from harness import keyring as kr
        data = request.json or {}
        slot = (data.get("id") or "").strip().lower()
        key = (data.get("key") or "").strip()
        base_url = (data.get("base_url") or "").strip().rstrip("/")
        model = (data.get("model") or "").strip()
        # THE CLEAN KEY: refuse un-sendable credentials at the door, in human
        # words — before any network call would die on them as a codec error.
        for _label, _v in (("key", key), ("endpoint", base_url)):
            _d = kr.secret_defect(_v)
            if _d:
                log.warning(f"keys-add refused ({slot}): defective {_label}: {_d}")
                return jsonify({"error": f"That {_label} can't be right — {_d}"}), 400
        aedk, broker = _aedk_and_broker()
        if _uses_local_ring(aedk) and not _local_keys_consented():
            return jsonify({"error": "Accept the local-agent permissions at /setup first."}), 403
        if not slot:
            return jsonify({"error": "The slot is required."}), 400
        # Required fields per slot kind (THE COMPATIBLE DIALECT): keyed slots
        # need a key; the keyless local brain needs a model (endpoint defaults
        # to Ollama); a custom endpoint needs both the endpoint and a key.
        if slot == "local":
            if not model:
                return jsonify({"error": "The local brain needs a model tag "
                                "(the model your local server hosts, e.g. "
                                "llama3.1)."}), 400
            base_url = base_url or "http://localhost:11434/v1"
        elif slot == "custom":
            if not base_url or not key:
                return jsonify({"error": "A custom endpoint needs both the "
                                "base URL and the key."}), 400
        elif not key:
            return jsonify({"error": "Both the slot and the key are required."}), 400
        manifest = kr.fetch_manifest(broker, _dotenv_path()) if not _uses_local_ring(aedk) else kr.complete_manifest(dict(kr._FALLBACK_MANIFEST), _dotenv_path())
        catalog = {c["id"]: c for c in
                   manifest.get("provider_keys", []) + manifest.get("comms_keys", [])}
        # §13.4: capability slots come from the extensions' declarations plus
        # whatever is already in the ring — not from a hardcoded list.
        from harness import capabilities, extensions
        try:
            _masked_ring = kr.masked(_ring_load(aedk))
        except Exception as exc:
            log.warning(f"keys-add: capability ring unavailable ({exc})")
            _masked_ring = {}
        cap_cards = {c["slot"]: c for c in
                     capabilities.capability_cards(extensions.discover(_data_root()), _masked_ring)}
        if capabilities.is_reserved(slot) and slot not in catalog:
            return jsonify({"error": "That slot is reserved."}), 400
        is_capability = slot in cap_cards and slot not in catalog
        if slot not in catalog and not is_capability:
            return jsonify({"error": f"Unknown key slot: {slot}."}), 400
        if not is_capability and catalog[slot].get("status") != "live":
            return jsonify({"error": f"{catalog[slot].get('label', slot)} support "
                            "is not released yet — the slot will light up here "
                            "when it is."}), 400
        if is_capability:
            _prefix = (cap_cards[slot].get("prefix") or "").strip()
            if _prefix and not key.startswith(_prefix):
                return jsonify({"error": f"That key doesn't look right — it should "
                                f"start with {_prefix}."}), 400
        # Live validation, per slot kind.
        if slot in ("local", "custom"):
            reason = _validate_endpoint_slot(slot, base_url, key)
        elif slot in kr.provider_slots(_dotenv_path()):
            reason = _validate_brain_key(slot, key)
        else:
            reason = _validate_capability_key(slot, key)
        if reason:
            log.warning(f"keys-add refused ({slot}): validation: {reason}")
            return jsonify({"error": reason}), 400
        try:
            ring = _ring_load(aedk)
        except ValueError as e:
            log.warning(f"keys-add refused ({slot}): keyring unlock: {e}")
            return jsonify({"error": str(e)}), 400
        ring = kr.set_key(ring, slot, key)
        if model:
            ring[slot]["model"] = model
        if base_url and slot in ("local", "custom"):
            ring[slot]["base_url"] = base_url
        if slot not in kr.PROVIDER_SLOTS:
            from harness import provider_table
            _row = provider_table.row(slot, _dotenv_path())
            if _row and _row.get("base_url"):
                ring[slot]["base_url"] = _row["base_url"]
        _ring_save(aedk, ring)
        pushed = False
        try:
            pushed = _ring_push(aedk, broker)
        except Exception as e:
            log.warning(f"keyring push skipped: {e}")
        # Verify by substance on the sealed keyring:
        try:
            verify_ring = _ring_load(aedk)
            rec = verify_ring.get(slot) or {}
            key_stored = bool(rec.get("key") == key or
                              (slot == "local" and rec.get("model") == model))
            if not key_stored:
                log.error(f"keys-add WROTE NOTHING to keyring: {slot} missing after save")
                return jsonify({"error": "Failed to seal the key into the local keyring."}), 500
        except Exception as e:
            log.error(f"keys-add failed to verify sealed keyring: {e}")
            return jsonify({"error": f"Failed to verify sealed keyring: {e}"}), 500

        relaunch = False
        env_ok = True
        if slot in kr.provider_slots(_dotenv_path()):
            # THE ANCHOR DOCTRINE (2026-08-03):
            # The Aedelgard broker anchors the thinking unless specifically chosen.
            # An attachment to the keyring does NOT automatically hijack the thinking.
            # Only if this slot is already carrying the thinking (active in the ring or
            # running process) does it land in .env and relaunch the body.
            # The running provider is read from the body's .env (what the
            # relaunch boots from), NOT os.environ — the process env is a
            # surrogate that can drift from the file (an inherited shell
            # var, a pending setup change). Fall back to the env only when
            # the file names no provider at all.
            _file_prov = kr.env_get(_dotenv_path(), "AGENT_PROVIDER")
            _running = (_file_prov if _file_prov is not None
                        else os.environ.get("AGENT_PROVIDER", ""))
            is_active = (kr.active_brain(ring) == slot or
                         _running.strip().lower() == slot)
            if is_active:
                ring = kr.set_active(ring, slot)
                _ring_save(aedk, ring)
                _ring_config(aedk, broker, ring)
                relaunch = True
                _var = kr.BRAIN_KEY_VARS.get(slot)
                if not _uses_local_ring(aedk) and _var and key:
                    env_ok = kr.env_carries(_dotenv_path(), _var, key)
            if not env_ok:
                log.error(f"keys-add WROTE NOTHING: {slot} sealed but absent "
                          f"from .env after rewrite — refusing to claim success")
                return jsonify({"error": "The key was sealed but did not land in "
                                "the body's runtime config — nothing will "
                                "relaunch. This is a bug worth reporting; "
                                "body.log carries the trail."}), 500
        if is_capability and slot not in kr.provider_slots(_dotenv_path()):
            # §13.5: attach the key to the process env and wake the extension
            # without a restart. The response never asks for a relaunch.
            os.environ[capabilities.env_var(slot)] = key
            _legacy = capabilities.LEGACY_ENV.get(slot)
            if _legacy:
                os.environ[_legacy] = key
            try:
                from harness import ext_runtime
                ext_runtime.reload(_data_root())
            except Exception as exc:
                log.warning(f"keys-add: extension reload after {slot} failed ({exc})")
        log.info(f"keys-add ok: slot={slot} synced={pushed} "
                 f"env_verified={env_ok} relaunch={relaunch}")
        from harness import key_health
        key_health.clear(Path(_dotenv_path()).parent, slot)
        return jsonify({"status": "ok", "slot": slot, "synced": pushed,
                        "relaunch": relaunch})


def register_keys_active(
        app, *, _dotenv_path, _aedk_and_broker, _uses_local_ring, _ring_load, _ring_save,
        _ring_config, _ring_push, _local_keys_consented):
    """Inline keys, and choosing the active key."""
    @app.route("/api/keys/inline", methods=["POST"])
    def api_keys_inline():
        """Provider secrets belong in the encrypted credential manager."""
        return jsonify({"ok": False, "error": "Manage encrypted provider credentials at /keys.", "keys_url": "/keys"}), 409

    @app.route("/api/keys/active", methods=["POST"])
    def api_keys_set_active():
        """Choose which attached brain carries the thinking (THE COMPATIBLE
        DIALECT: the ring's user-chosen '_active' replaces hardcoded vendor
        precedence). Body JSON: {"slot": "anthropic"|...|"aedelgard"}."""
        from harness import keyring as kr
        data = request.json or {}
        slot = (data.get("slot") or "").strip().lower()
        aedk, broker = _aedk_and_broker()
        if _uses_local_ring(aedk) and not _local_keys_consented():
            return jsonify({"error": "Accept the local-agent permissions at /setup first."}), 403
        try:
            ring = _ring_load(aedk)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if _uses_local_ring(aedk) and slot in ("", "aedelgard", "relay"):
            return jsonify({"error": "Choose an attached provider. Cloud sync does not provide inference."}), 400
        if slot in ("", "aedelgard", "relay"):
            ring = kr.set_active(ring, None)
            # Explicit relay choice must also silence legacy precedence:
            # an empty _active means "legacy order", so mark it deliberately.
            if any(kr.slot_attached(ring, s) for s in kr.provider_slots(_dotenv_path())):
                ring["_active"] = "aedelgard"
        else:
            if slot not in kr.provider_slots(_dotenv_path()):
                return jsonify({"error": f"Unknown brain slot: {slot}."}), 400
            if not kr.slot_attached(ring, slot):
                return jsonify({"error": f"No {slot} attachment on the ring — "
                                "attach it first."}), 400
            ring = kr.set_active(ring, slot)
        _ring_save(aedk, ring)
        pushed = False
        try:
            pushed = _ring_push(aedk, broker)
        except Exception as e:
            log.warning(f"keyring push skipped: {e}")
        _ring_config(aedk, broker, ring)
        return jsonify({"status": "ok", "active": kr.active_brain(ring) or ("unconfigured" if _uses_local_ring(aedk) else "aedelgard"),
                        "synced": pushed, "relaunch": True})


def register_keys_github(
        app, *, _aedk_and_broker, _uses_local_ring, _ring_load, _ring_save, _local_keys_consented):
    """GitHub accounts: state, add, default, remove."""
    # ── GitHub multi-account attachments (/api/keys/github) ──────────
    # GitHub is a *capability*, not a thinking brain: named accounts live under
    # data["github"] in the sealed ring. These more-specific routes MUST be
    # registered before the generic /api/keys/<slot> rules below so Flask routes
    # GET/POST /api/keys/github and POST /api/keys/github/default here.

    @app.route("/api/keys/github", methods=["GET"])
    def api_keys_github_state():
        from harness import keyring as kr
        aedk, _broker = _aedk_and_broker()
        try:
            ring = _ring_load(aedk)
            info = kr.masked(ring).get("github") or {"present": False, "default": None, "accounts": {}}
        except (ValueError, OSError) as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"present": bool(info.get("present")),
                        "default": info.get("default"),
                        "accounts": info.get("accounts") or {}})

    @app.route("/api/keys/github", methods=["POST"])
    def api_keys_github_add():
        from harness import keyring as kr
        from harness import redact
        import httpx
        data = request.json or {}
        aedk, _broker = _aedk_and_broker()
        if _uses_local_ring(aedk) and not _local_keys_consented():
            return jsonify({"error": "Accept the local-agent permissions at /setup first."}), 403
        account = (data.get("account") or "").strip()
        token = (data.get("token") or data.get("key") or "").strip()
        host = (data.get("host") or "github.com").strip() or "github.com"
        if not token:
            return jsonify({"error": "A GitHub token is required."}), 400
        defect = kr.secret_defect(token)
        if defect:
            log.warning(f"github-add refused: defective token: {defect}")
            return jsonify({"error": f"That token can't be right — {defect}"}), 400
        user = account
        scopes: list[str] = []
        try:
            r = httpx.get(
                "https://api.github.com/user",
                headers={"Authorization": f"Bearer {token}",
                         "Accept": "application/vnd.github+json"},
                timeout=10.0,
            )
            if r.status_code in (401, 403):
                return jsonify({"error": "GitHub rejected that token (invalid or expired)."}), 400
            if r.status_code == 200:
                try:
                    user = (r.json() or {}).get("login") or account
                except Exception:
                    user = account
                scopes = [s.strip() for s in
                          (r.headers.get("X-OAuth-Scopes") or "").split(",") if s.strip()]
        except Exception as e:
            log.warning(f"github key validation skipped (network): {e}")
        if not account:
            account = user
        if not account:
            return jsonify({"error": "Give the account a name (or a token whose "
                            "user GitHub will report)."}), 400
        try:
            ring = _ring_load(aedk)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        ring = kr.set_github_account(ring, account=account, token=token,
                                     user=user, host=host, scopes=scopes)
        _ring_save(aedk, ring)
        redact.register_secret(token)
        log.info(f"github-add ok: account={account} user={user} scopes={scopes}")
        return jsonify({"status": "ok", "account": account, "user": user,
                        "default": kr.github_accounts(ring)["default"],
                        "scopes": scopes})

    @app.route("/api/keys/github/default", methods=["POST"])
    def api_keys_github_default():
        from harness import keyring as kr
        data = request.json or {}
        aedk, _broker = _aedk_and_broker()
        if _uses_local_ring(aedk) and not _local_keys_consented():
            return jsonify({"error": "Accept the local-agent permissions at /setup first."}), 403
        account = (data.get("account") or "").strip()
        try:
            ring = _ring_load(aedk)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        try:
            ring = kr.set_github_default(ring, account)
        except ValueError:
            return jsonify({"error": f"No GitHub account named {account}."}), 404
        _ring_save(aedk, ring)
        return jsonify({"status": "ok", "default": account})

    @app.route("/api/keys/github/<account>", methods=["DELETE"])
    def api_keys_github_remove(account):
        from harness import keyring as kr
        aedk, _broker = _aedk_and_broker()
        if _uses_local_ring(aedk) and not _local_keys_consented():
            return jsonify({"error": "Accept the local-agent permissions at /setup first."}), 403
        try:
            ring = _ring_load(aedk)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if account not in kr.github_accounts(ring)["accounts"]:
            return jsonify({"error": f"No GitHub account named {account}."}), 404
        ring = kr.remove_github_account(ring, account)
        _ring_save(aedk, ring)
        return jsonify({"status": "ok", "removed": account,
                        "default": kr.github_accounts(ring)["default"]})


def register_keys_remove_test(
        app, *, _data_root, _dotenv_path, _aedk_and_broker, _uses_local_ring, _ring_load,
        _ring_save, _ring_config, _ring_push, _local_keys_consented):
    """Remove a key; test a key."""
    @app.route("/api/keys/<slot>", methods=["DELETE"])
    def api_keys_remove(slot):
        from harness import keyring as kr
        slot = slot.strip().lower()
        aedk, broker = _aedk_and_broker()
        if _uses_local_ring(aedk) and not _local_keys_consented():
            return jsonify({"error": "Accept the local-agent permissions at /setup first."}), 403
        try:
            ring = _ring_load(aedk)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if slot not in ring:
            return jsonify({"error": f"No {slot} key on the ring."}), 404
        was_active = (kr.active_brain(ring) == slot or
                      os.environ.get("AGENT_PROVIDER", "").strip().lower() == slot)
        ring = kr.remove_key(ring, slot)
        _ring_save(aedk, ring)
        try:
            _ring_push(aedk, broker)
        except Exception as e:
            log.warning(f"keyring push skipped: {e}")
        relaunch = False
        if slot in kr.provider_slots(_dotenv_path()) and was_active:
            _ring_config(aedk, broker, ring)
            relaunch = True
        if slot not in kr.provider_slots(_dotenv_path()):
            # §13.5: withdrawing a capability key makes the extension dormant
            # again on this body, without a restart.
            from harness import capabilities
            os.environ.pop(capabilities.env_var(slot), None)
            _legacy = capabilities.LEGACY_ENV.get(slot)
            if _legacy:
                os.environ.pop(_legacy, None)
            try:
                from harness import ext_runtime
                ext_runtime.reload(_data_root())
            except Exception as exc:
                log.warning(f"keys-remove: extension reload after {slot} failed ({exc})")
        from harness import key_health
        key_health.clear(Path(_dotenv_path()).parent, slot)
        return jsonify({"status": "ok", "removed": slot, "relaunch": relaunch})

    @app.route("/api/keys/<slot>/test", methods=["POST"])
    def api_keys_test(slot):
        """Prove a key with the cheapest call and record the outcome.

        Writes no key, so no consent is needed; the global origin gate still
        guards it like the other /api/keys mutations."""
        from harness import key_health
        slot = slot.strip().lower()
        aedk, _broker = _aedk_and_broker()
        try:
            ring = _ring_load(aedk)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        entry = ring.get(slot)
        if not isinstance(entry, dict):
            return jsonify({"error": f"No {slot} key on the ring."}), 404
        root = Path(_dotenv_path()).parent
        status, reason = key_health.probe(slot, entry)
        key_health.record(root, slot, status, reason)
        return jsonify({"slot": slot, "status": status, "reason": reason,
                        "checked": key_health.load(root).get(slot, {}).get("checked")})


def register_aedk(app, *, _data_root, _dotenv_path, _aedk_and_broker, _validate_brain_key):
    """Reveal or change the Aedelgard key."""
    # ── The door itself: reveal + change the aedk (THE TURNED KEY) ────
    # The one key IS the account. /keys shows it scrambled; the eye reveals
    # it on demand (browser -> localhost and no further); and it may be
    # CHANGED here — the only place. The change re-seals keyring.enc under
    # the new key so every attachment survives, rewrites .env, and asks the
    # body to re-awaken. The blind mind-vault re-seals itself on its next
    # push (it derives from the aedk at push time).

    @app.route("/api/aedk", methods=["GET"])
    def api_aedk_reveal():
        from tower.keychain_routes import reveal_guard
        denied = reveal_guard(app)
        if denied is not None:
            return denied
        aedk, _b = _aedk_and_broker()
        resp = jsonify({"present": bool(aedk), "key": aedk})
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Pragma"] = "no-cache"
        return resp

    @app.route("/api/aedk", methods=["POST"])
    def api_aedk_change():
        from harness import keyring as kr
        data = request.json or {}
        new = (data.get("key") or "").strip().strip('\'"')
        old, broker = _aedk_and_broker()
        from harness import local_keyring as lk
        if lk.exists(_dotenv_path()):
            return jsonify({"error": "Use the backup connection flow for this local workspace; legacy key rotation is not supported."}), 409
        if not old:
            return jsonify({"error": "This body runs without an Aedelgard key "
                            "— set one via setup, not here."}), 403
        if not new:
            return jsonify({"error": "Paste the new Aedelgard key (aedk_…)."}), 400
        if not new.startswith(("aedk_", "aedkp_", "grk_")):
            if new.startswith("sk-"):
                return jsonify({"error": "That looks like a model-provider key "
                                "(sk-…), not an Aedelgard key. Provider keys "
                                "attach in the slots below — this field is for "
                                "the Aedelgard key itself."}), 400
            return jsonify({"error": "That's not an Aedelgard key — it should "
                            "start with aedk_ (or grk_ for admin-issued keys)."}), 400
        if new == old:
            return jsonify({"error": "That is already the key in production."}), 400
        reason = _validate_brain_key("aedelgard", new, broker=broker)
        if reason:
            return jsonify({"error": reason}), 400
        # Re-seal the ring under the new key — attachments survive the turn.
        try:
            ring = kr.load(_dotenv_path(), old)
        except (ValueError, OSError):
            ring = {}  # unreadable old ring: start clean rather than brick /keys
        kr.save(_dotenv_path(), new, ring)
        kr.rewrite_env(_dotenv_path(), ring, new, broker)
        try:
            from harness.keyring import KeyringSyncClient
            KeyringSyncClient(broker_url=broker, aedk=new).push(_dotenv_path())
        except Exception as e:
            log.warning(f"keyring push skipped after aedk change: {e}")
        # THE THREAD HOLDS ACROSS THE TURN (v0.18.0): a parting snapshot
        # under the old lock, a fresh seal under the new one — so there is
        # never a moment when the newest backup answers only to a key being
        # abandoned. Best-effort, receipted, never forced past the base law.
        try:
            from harness import mind_sync as ms
            vault = ms.migrate_vault_on_key_turn(_data_root(), old, new, broker)
        except Exception as e:  # the escort must never fail the turn itself
            log.warning(f"vault migration skipped after aedk change: {e}")
            vault = {"error": str(e)[:200]}
        return jsonify({"status": "ok", "relaunch": True, "vault": vault})
