"""Read-only views: drone briefs and tide, the fold, the delta and the manifest.

Moved out of ``tower/app.py::create_tower`` unchanged; ``create_tower`` calls the
register functions below and hands each the helpers it reads.
"""
from datetime import datetime, timezone

from flask import jsonify, render_template, request, send_from_directory


def register_drone_views(app):
    """Drone state, briefs and tide, and their pages."""
    @app.route("/favicon.ico")
    def favicon_ico():
        # THE MARK ON EVERY TAB: browsers ask /favicon.ico at the site root, not
        # the per-page <link>; answer with the Aedelgard tile instead of a 404.
        return send_from_directory(app.static_folder, "logo-tile.svg",
                                   mimetype="image/svg+xml")

    @app.route("/api/drone", methods=["GET"])
    def api_drone_get():
        """The selected worker drone + its live queue, for the keybar's drone
        field. Never 500s: a body with no drone configured answers cleanly."""
        clean = {"selected": None, "running": 0, "waiting": 0,
                 "qualified": False, "keyed": False, "words": None}
        try:
            from harness import drone_service
            st = drone_service.state() or {}
            out = dict(clean)
            for key in clean:
                if key in st:
                    out[key] = st[key]
            return jsonify(out)
        except Exception:
            return jsonify(dict(clean))

    @app.route("/api/drone/brief/<job_id>", methods=["GET"])
    def api_drone_brief_get(job_id):
        """The stored brief record for a job: 200 when found, else 404.
        Never 500s (including a malformed id or no drone configured)."""
        try:
            from harness import drone_service
            rec = drone_service.brief(job_id)
        except Exception:
            rec = None
        if rec is None:
            return jsonify({"error": "not found"}), 404
        return jsonify(rec)

    @app.route("/api/drone/tide", methods=["GET"])
    def api_drone_tide():
        """The TIDE snapshot: always 200 JSON, never 500s (no drone configured,
        a broken body or a malformed ledger all answer an empty snapshot)."""
        fallback = {"at_work": 0, "stalled": 0, "groups": []}
        try:
            from harness import drone_service
            return jsonify(drone_service.tide())
        except Exception:
            return jsonify(dict(fallback))

    @app.route("/api/drone/briefs", methods=["GET"])
    def api_drone_briefs():
        """The newest stored briefs for the list: always 200, a bad limit is
        the default. Never 500s (including no drone configured)."""
        try:
            from harness import drone_service
            try:
                limit = int(request.args.get("limit", ""))
            except (TypeError, ValueError):
                limit = 20
            briefs = drone_service.recent_briefs(limit)
        except Exception:
            briefs = []
        return jsonify({"briefs": briefs})

    @app.route("/drone/briefs", methods=["GET"])
    def drone_briefs_page():
        """The list of stored briefs, newest first. Never 500s."""
        try:
            from harness import drone_service
            briefs = drone_service.recent_briefs(50)
        except Exception:
            briefs = []
        return render_template("drone_briefs.html", briefs=briefs)

    @app.route("/drone/brief/<job_id>", methods=["GET"])
    def drone_brief_page(job_id):
        """One stored brief card, 404 with a plain page when missing or
        malformed. Never 500s (including no drone configured)."""
        try:
            from harness import drone_service
            rec = drone_service.brief(job_id)
        except Exception:
            rec = None
        if not isinstance(rec, dict):
            return render_template("drone_brief.html", rec=None), 404
        return render_template("drone_brief.html", rec=rec)


def register_fold_delta_manifest(app, agent, *, _catalogue_view):
    """The fold, delta and manifest, each as JSON and as a page."""
    @app.route("/api/fold", methods=["GET"])
    def api_fold():
        """The Lean Daily's fold reports. Always 200 (empty when there is no
        agent or anything fails). daily_folds is reached through the module so
        tests can monkeypatch it."""
        try:
            from harness import fold, prompt_budget
            folds = fold.daily_folds(agent.memory.memory_dir,
                                     caps=prompt_budget.load_caps(agent.memory.config_dir))
        except Exception:
            folds = []
        return jsonify({"folds": folds})

    @app.route("/fold", methods=["GET"])
    def fold_page():
        """One card per fold: what was cut, which facts survived, and the way
        back to the verbatim original. Never 500s."""
        try:
            from harness import fold, prompt_budget
            folds = fold.daily_folds(agent.memory.memory_dir,
                                     caps=prompt_budget.load_caps(agent.memory.config_dir))
        except Exception:
            folds = []
        return render_template("fold.html", folds=folds)

    def _delta_payload():
        """Gather the ladder labels and the catalogue rows, then hand them to
        the pure core. Raises only if the core itself does; the callers catch."""
        from harness import delta
        rungs = []
        prov = getattr(agent, "provider", None)
        if getattr(prov, "name", None) == "fallback":
            rungs = [getattr(r, "label", "") for r in getattr(prov, "_rungs", [])]
        return delta.build(rungs, getattr(agent, "model", None), _catalogue_view())

    @app.route("/api/delta", methods=["GET"])
    def api_delta():
        """The computed cross-relational delta for the pinned provider ring.
        Always 200: a broken source yields an honest empty state, never a 500."""
        try:
            return jsonify(_delta_payload())
        except Exception as exc:
            return jsonify({"relations": [], "rows": [], "divergences": [],
                            "notes": [],
                            "generated_at": datetime.now(timezone.utc).strftime(
                                "%Y-%m-%dT%H:%M:%SZ"),
                            "error": str(exc)})

    @app.route("/delta", methods=["GET"])
    def delta_page():
        """The read-only Delta Inspector: pinned rows, one column per relation,
        a marker on any divergent row. Never 500s."""
        try:
            payload = _delta_payload()
        except Exception as exc:
            payload = {"relations": [], "rows": [], "divergences": [],
                       "notes": [], "error": str(exc)}
        return render_template("delta.html", p=payload)

    @app.route("/api/manifest", methods=["GET"])
    def api_manifest():
        """The build ledger's sections. Always 200 (empty when there is no
        agent or anything fails). manifest.load is reached through the module
        so tests can monkeypatch it."""
        try:
            from harness import manifest
            sections = manifest.load(agent.memory.memory_dir)
        except Exception:
            sections = []
        return jsonify({"sections": sections})

    @app.route("/manifest", methods=["GET"])
    def manifest_page():
        """The build ledger, read-only: one table per section. Never 500s."""
        try:
            from harness import manifest
            sections = manifest.load(agent.memory.memory_dir)
        except Exception:
            sections = []
        return render_template("manifest.html", sections=sections)
