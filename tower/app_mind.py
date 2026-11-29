"""The Mind's files: browse, read, export and import the mind's own documents, and erase.

Moved out of ``tower/app.py::create_tower`` unchanged; ``create_tower`` calls the
register functions below and hands each the helpers it reads.
"""
import logging
import threading as _threading
from datetime import datetime
from pathlib import Path

from flask import jsonify, request

log = logging.getLogger("aedelgard.tower")


def register_mind_files(app, *, _mind_dirs, _data_root):
    """Browse, read, export and import the mind's files."""
    _MIND_EXTS = {".md", ".txt", ".json", ".yaml", ".yml"}

    @app.route("/api/mind/files")
    def api_mind_files():
        out = {}
        for label, base in _mind_dirs().items():
            files = []
            if base.is_dir():
                for f in sorted(base.rglob("*")):
                    if f.name == "active_vision.txt":
                        continue  # legacy pre-corridor pointer — compass supersedes it
                    if f.is_file() and f.suffix.lower() in _MIND_EXTS:
                        st = f.stat()
                        files.append({
                            "name": str(f.relative_to(base)).replace("\\", "/"),
                            "size": st.st_size,
                            "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                        })
            out[label] = files
        return jsonify(out)

    @app.route("/api/mind/file")
    def api_mind_file():
        area = request.args.get("area", "")
        name = request.args.get("name", "")
        base = _mind_dirs().get(area)
        if base is None:
            return jsonify({"error": "unknown area"}), 400
        target = (base / name).resolve()
        # Sandbox: the viewer may never leave the mind's own folders.
        if base != target and base not in target.parents:
            return jsonify({"error": "path escapes the mind"}), 400
        if target.suffix.lower() not in _MIND_EXTS or not target.is_file():
            return jsonify({"error": "not found"}), 404
        try:
            return jsonify({"name": name,
                            "content": target.read_text(encoding="utf-8", errors="replace")})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/mind/export")
    def api_mind_export():
        """Download your whole mind: one zip of everything that MAKES the mind
        (config/soul, daily memory + verbatim journal, the palace with its
        vectors, the temporal knowledge graph, skills) and NOTHING that
        unlocks it (no .env, no keys, no keyring). The mind travels; the
        locks stay. ONE policy, ONE home: this is byte-for-byte the same
        zip the Living Shadow seals — build_mind_zip — so the download and
        the vault can never disagree about what a mind is (2026-09-10: the
        hand-rolled walk here missed the root knowledge graph, exactly as
        the vault did)."""
        import os as _os
        import tempfile
        from harness.mind_sync import build_mind_zip
        data_root = _data_root()
        tmp = tempfile.NamedTemporaryFile(prefix="aedelgard-mind-", suffix=".zip",
                                          delete=False)
        try:
            tmp.write(build_mind_zip(data_root))
            tmp.close()
        except Exception as e:
            tmp.close()
            try:
                _os.unlink(tmp.name)
            except Exception:
                pass
            return jsonify({"error": str(e)}), 500
        from flask import send_file, after_this_request

        @after_this_request
        def _cleanup(resp):
            try:
                _os.unlink(tmp.name)
            except Exception:
                pass
            return resp

        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        return send_file(tmp.name, as_attachment=True,
                         download_name=f"aedelgard-mind-{stamp}.zip",
                         mimetype="application/zip")

    # ── The plain export (readable without Aedelgard) ────────────
    # One status dict per app (never module-level): the import runs in a
    # background thread and the page polls for it.
    _plain_import_lock = _threading.Lock()
    _plain_import_status = {
        "state": "idle",
        "counts": None,
        "error": None,
        "restart_needed": False,
        "done": 0,
        "total": 0,
    }

    @app.route("/api/mind/export-plain")
    def api_mind_export_plain():
        """Download the whole mind as plain JSON lines — readable without
        Aedelgard. Larger than the sealed zip, and it rebuilds its search
        index when imported."""
        import os as _os
        import tempfile
        from harness.plain_export import write_plain_export
        data_root = _data_root()
        tmp = tempfile.NamedTemporaryFile(prefix="aedelgard-mind-plain-",
                                          suffix=".zip", delete=False)
        tmp.close()
        try:
            write_plain_export(data_root, tmp.name)
        except Exception as e:
            try:
                _os.unlink(tmp.name)
            except Exception:
                pass
            return jsonify({"error": str(e)}), 500
        from flask import send_file, after_this_request

        @after_this_request
        def _cleanup(resp):
            try:
                _os.unlink(tmp.name)
            except Exception:
                pass
            return resp

        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        return send_file(tmp.name, as_attachment=True,
                         download_name=f"aedelgard-mind-plain-{stamp}.zip",
                         mimetype="application/zip")

    @app.route("/api/mind/import-plain", methods=["POST"])
    def api_mind_import_plain():
        """Import a plain export into an empty mind, in the background."""
        from harness.plain_export import import_plain_export, PlainImportError
        f = request.files.get("file")
        if f is None:
            return jsonify({"error": "No file uploaded."}), 400
        zip_bytes = f.read()
        if not zip_bytes:
            return jsonify({"error": "The uploaded file is empty."}), 400
        with _plain_import_lock:
            if _plain_import_status["state"] == "running":
                return jsonify({"error": "An import is already running."}), 409
            _plain_import_status.update({"state": "running", "counts": None,
                                         "error": None, "restart_needed": False,
                                         "done": 0, "total": 0})
        data_root = _data_root()

        def _progress(done, total):
            with _plain_import_lock:
                _plain_import_status.update({"done": done, "total": total})

        def _run():
            try:
                counts = import_plain_export(data_root, zip_bytes,
                                             progress=_progress)
                with _plain_import_lock:
                    _plain_import_status.update({"state": "done", "counts": counts,
                                                 "error": None, "restart_needed": True})
            except PlainImportError as e:
                with _plain_import_lock:
                    _plain_import_status.update({"state": "error", "counts": None,
                                                 "error": str(e), "restart_needed": False})
            except Exception as e:
                with _plain_import_lock:
                    _plain_import_status.update({"state": "error", "counts": None,
                                                 "error": str(e), "restart_needed": False})

        _threading.Thread(target=_run, daemon=True).start()
        return jsonify({"state": "running"}), 202

    @app.route("/api/mind/import-plain/status")
    def api_mind_import_plain_status():
        with _plain_import_lock:
            return jsonify(dict(_plain_import_status))


def register_mind_erase(app):
    """Erase the mind."""
    @app.route("/api/mind/erase", methods=["POST"])
    def api_mind_erase():
        """Deliberate destruction — the ceremony, never a side effect (v0.7.2).

        MSIX uninstall removes the BODY; it cannot and should not touch the
        mind at ~/.aedelgard. This is the one consented door that does:
        requires the exact typed phrase, wipes the data dir best-effort
        (live sqlite/chroma handles may pin files on Windows — leftovers are
        reported honestly), then shuts the body down. Export first — the UI
        offers "Download your whole mind" as the last gesture before the cut.
        """
        import os, shutil, threading, time
        data = request.json or {}
        if (data.get("confirm") or "").strip() != "ERASE MY MIND":
            return jsonify({"error": 'Type the exact phrase "ERASE MY MIND" to confirm.'}), 400

        dotenv = os.environ.get("AEDELGARD_DOTENV")
        if not dotenv:
            return jsonify({"error": ("Erase is a native-body feature. This looks like a "
                                       "source/Docker run — delete the data directory "
                                       "yourself if you mean it.")}), 400
        root = Path(dotenv).resolve().parent
        # Hard guard: only ever erase a dot-directory under the user's home.
        # A misconfigured AEDELGARD_DOTENV must never turn this into rm -rf.
        if Path.home().resolve() not in root.parents or not root.name.startswith("."):
            return jsonify({"error": f"Refusing to erase {root} — not a data dir under home."}), 400

        deleted, leftovers = 0, []
        for child in sorted(root.iterdir()):
            try:
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
                deleted += 1
            except Exception:
                leftovers.append(child.name)

        log.warning(f"MIND ERASED by user request: {root} (deleted={deleted}, leftovers={leftovers})")

        def _shutdown():
            time.sleep(1.5)
            try:
                from packaging.common.body_launch import _kill_window_child
                _kill_window_child()
            except Exception:
                pass
            os._exit(0)
        threading.Thread(target=_shutdown, daemon=True).start()

        return jsonify({"status": "erased", "path": str(root), "deleted": deleted,
                        "leftovers": leftovers,
                        "note": ("The body will now close. Uninstall it from Windows "
                                  "Settings if you're leaving — or relaunch to begin "
                                  "again at temporal-index-zero.")})
