"""Backup and sync: the backup and media pages, cloud backup, push, pull and restore.

Moved out of ``tower/app.py::create_tower`` unchanged; ``create_tower`` calls the
register functions below and hands each the helpers it reads.
"""
import os

from flask import jsonify, render_template, request


def register_backup(app, *, _data_root, _dotenv_path, _aedk_and_broker, _local_keys_consented):
    """The backup and media pages; backup preferences, preview and connect."""
    @app.route("/backup")
    def backup_page():
        return render_template("backup.html")

    @app.route("/media")
    def media_page():
        return render_template("media.html")

    @app.route("/api/backup/preferences", methods=["GET", "POST"])
    def api_backup_preferences():
        from harness import backup_preferences as bp
        root = _data_root()
        if request.method == "POST":
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                return jsonify({"error": "Provide a backup preference."}), 400
            # This records preference only; never attaches a key or enables sync.
            if data.get("mode") not in ("self_managed", "dismissed", "undecided"):
                return jsonify({"error": "Choose self-managed, dismissed, or undecided."}), 400
            try:
                bp.save(root, mode=data["mode"], invitation_seen=True,
                        reminders_opt_in=False)
            except (ValueError, OSError):
                return jsonify({"error": "Could not save the preference safely."}), 400
        state = bp.load(root)
        aedk, _ = _aedk_and_broker()
        from harness.device_key import is_device_key
        return jsonify({"preference": state, "cloud_key_present": bool(aedk),
                        "cloud_key_private": is_device_key(aedk),
                        "reminders_available": False})

    @app.route("/api/backup/preview", methods=["POST"])
    def api_backup_preview():
        """Read-only destination inspection. Never persist credentials or mutate memory."""
        from harness import local_keyring as lk
        from harness.keyring import secret_defect
        from harness.mind_sync import MindSyncClient, local_mind_footprint
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Provide a cloud key."}), 400
        key = data.get("key")
        if not isinstance(key, str):
            return jsonify({"error": "Provide an Aedelgard cloud key."}), 400
        key = key.strip()
        if not key.startswith(("aedk_", "aedkp_", "grk_")) or secret_defect(key):
            return jsonify({"error": "That is not a valid Aedelgard cloud key format."}), 400
        if not _local_keys_consented():
            return jsonify({"error": "Complete local setup and accept its permissions first."}), 403
        try:
            if not lk.configured(_dotenv_path()):
                return jsonify({"error": "Configure your local model provider first."}), 409
            # Fixed service origin: a caller-supplied URL cannot receive the key.
            # Preview uses a non-persistent fingerprint; no device file is created.
            remote = MindSyncClient(broker_url="https://hq.aedelgard.com", aedk=key,
                                    device_fingerprint="backup-preview").meta()
            if not isinstance(remote, dict) or type(remote.get("exists")) is not bool:
                raise ValueError("Unrecognised destination metadata")
            local = local_mind_footprint(_data_root())
        except Exception:
            # Provider/network exceptions may contain sensitive request details.
            return jsonify({"error": "Could not inspect the backup destination. Nothing was connected or changed."}), 400
        return jsonify({"connected": False, "key_saved": False,
                        "remote_exists": remote["exists"],
                        "local_files": local.get("files", 0),
                        "requires_explicit_choice": True,
                        "note": "Inspection only. No memory uploaded or restored; automatic sync is unchanged."})

    @app.route("/api/backup/connect", methods=["POST"])
    def api_backup_connect():
        from harness.cloud_connection import connect, BROKER
        from harness.keyring import secret_defect
        from harness.mind_sync import MindSyncClient
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") != "CONNECT WITHOUT TRANSFERRING MEMORY":
            return jsonify({"error": "Confirm connection without uploading or restoring memory."}), 400
        if not _local_keys_consented():
            return jsonify({"error": "Accept local setup permissions first."}), 403
        key = data.get("key")
        if not isinstance(key, str) or not key.startswith(("aedk_", "aedkp_", "grk_")) or secret_defect(key):
            return jsonify({"error": "Provide a valid cloud key."}), 400
        try:
            remote = MindSyncClient(broker_url=BROKER, aedk=key,
                                    device_fingerprint="backup-preview").meta()
            if not isinstance(remote, dict) or type(remote.get("exists")) is not bool:
                raise ValueError("Invalid metadata")
            out = connect(_dotenv_path(), key)
        except Exception:
            return jsonify({"error": "Could not connect safely. No memory was transferred. Check the key and existing connection; automatic sync may remain off."}), 400
        out["remote_exists"] = remote["exists"]
        out["note"] = "Choose backup or restore separately. Provider credentials remain local."
        return jsonify(out)


def register_sync(app, *, _sync_client, _data_root):
    """Sync status, push, pull, restore and the shadow copy."""
    @app.route("/api/sync/status", methods=["GET"])
    def api_sync_status():
        """Is there a sealed mind in the cloud vault? (meta only — the
        broker cannot see inside, and neither does this call)."""
        try:
            return jsonify(_sync_client().meta())
        except Exception as e:
            return jsonify({"error": str(e)}), 400

    @app.route("/api/sync/push", methods=["POST"])
    def api_sync_push():
        """Seal the whole mind under the user's own key, ship ciphertext.
        THE BASE LAW: an occupied vault is never overwritten by default —
        only the same lineage may update itself. Pass {"force": true} to
        replace deliberately (a sealed rescue copy is kept locally first)."""
        from harness.mind_sync import VaultOccupied
        data = request.get_json(silent=True) or {}
        force = bool(data.get("force"))
        try:
            client = _sync_client()
            if force:
                # 2026-10-02: Force must name what it replaces. The caller
                # echoes the vault copy's timestamp it was shown; a stale or
                # missing echo means the human did not see whose backup goes.
                meta = client.meta()
                stamp = meta.get("updated_at") or meta.get("uploaded_at")
                if meta.get("exists") and str(data.get("replaces")) != str(stamp):
                    return jsonify({"error": "Say which cloud copy you are replacing.",
                                    "occupied": True, "needs_replace_confirm": True,
                                    "vault": {"updated_at": stamp, "size": meta.get("size")}}), 409
            return jsonify(client.push(_data_root(), force=force))
        except VaultOccupied as e:
            vault = {}
            try:
                m = _sync_client().meta()
                vault = {"updated_at": m.get("updated_at") or m.get("uploaded_at"), "size": m.get("size")}
            except Exception:
                pass
            return jsonify({"error": str(e), "occupied": True, "vault": vault}), 409
        except Exception as e:
            return jsonify({"error": str(e)}), 400

    @app.route("/api/sync/pull", methods=["POST"])
    def api_sync_pull():
        """Fetch the sealed mind, open it HERE with OUR key, restore.
        Restart the body afterwards so every layer reloads the mind.

        THE LAW OF THE ONE DANGEROUS GESTURE (v0.18.0): replacing a
        non-empty local mind requires BOTH explicit consent (the confirm
        flag, granted by a human who read plain words) AND an automatic
        local rescue copy, written first, unconditionally (inside pull).
        Consent can be misclicked; the rescue makes the misclick
        survivable."""
        from harness import mind_sync as ms
        data = request.get_json(silent=True) or {}
        fp = ms.local_mind_footprint(_data_root())
        if fp["files"] and not data.get("confirm"):
            return jsonify({
                "needs_confirm": True, "files": fp["files"],
                "days": fp["days"],
                "error": (f"This body already carries a mind — {fp['files']} "
                          f"files, roughly {fp['days']} day(s) of memory. "
                          "Restoring from the vault will replace it. A rescue "
                          "copy is saved to vault_rescue/ first either way. "
                          "Confirm to proceed.")}), 409
        try:
            from harness.pending_restore import stage
            client = _sync_client()
            response = client._request("GET", "/v1/sync/mind")
            if response.status_code != 200:
                return jsonify({"error": "Could not download the restore snapshot."}), 400
            # Freeze automatic uploads before a queued restore can replace state.
            ms.set_continuous(_data_root(), False)
            return jsonify(stage(_data_root(), client.aedk, response.content))
        except Exception as e:
            return jsonify({"error": str(e)}), 400

    @app.route("/api/backup/restore/status", methods=["GET"])
    def api_backup_restore_status():
        """Report pending restore and rescue state for user visibility."""
        from harness import pending_restore as pr
        return jsonify(pr.status(_data_root()))

    @app.route("/api/backup/restore/cancel", methods=["POST"])
    def api_backup_restore_cancel():
        """Cancel a queued restore before restart, leaving local memory unchanged."""
        from harness import pending_restore as pr
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") is not True:
            return jsonify({"error": "Confirm cancellation of the pending restore."}), 400
        try:
            cancelled = pr.cancel(_data_root())
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 409
        return jsonify({"ok": True, "cancelled": cancelled})

    @app.route("/api/backup/restore/recover", methods=["POST"])
    def api_backup_restore_recover():
        """Never replace open databases through the live HTTP server."""
        return jsonify({"error": "Close Aedelgard and run offline rescue recovery; live rollback is disabled."}), 409

    @app.route("/api/sync/shadow", methods=["GET", "POST"])
    def api_sync_shadow():
        """The Living Shadow toggle + status chip. GET reports; POST sets
        {"continuous": bool}. Continuous is the default for aedk bodies —
        a blind fool's mind is backed up because they did nothing. BYO-key
        bodies have no cloud vault: the honest absence, never a dead
        switch."""
        from harness import mind_sync as ms
        root = _data_root()
        aedk_present = bool(os.environ.get("AEDELGARD_AEDK")
                            and os.environ.get("AEDELGARD_BROKER_URL"))
        if request.method == "POST":
            if not aedk_present:
                return jsonify({"error": "This body runs on your own provider "
                                "key — it has no cloud vault. Your mind stays "
                                "local; export it any time (Tower → Download "
                                "your mind)."}), 403
            data = request.get_json(silent=True)
            if not isinstance(data, dict) or type(data.get("continuous")) is not bool:
                return jsonify({"error": "Choose automatic backup explicitly: continuous must be true or false."}), 400
            state = ms.set_continuous(root, data["continuous"])
        else:
            state = ms.load_sync_state(root)
        last = float(state.get("last_push_at") or 0.0)
        dirty = ms.newest_mutation(root) > last
        return jsonify({
            "aedk_present": aedk_present,
            "continuous": bool(state.get("continuous", True)) and aedk_present,
            "last_push_at": last,
            "last_result": state.get("last_result", ""),
            "dirty": dirty,
            "stale_after_s": ms.STALE_AFTER_SECS})
