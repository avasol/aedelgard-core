"""Scars and principles: the scar list and ladder, scar actions, the scars page, soul principles.

Moved out of ``tower/app.py::create_tower`` unchanged; ``create_tower`` calls the
register functions below and hands each the helpers it reads.
"""
import logging
from datetime import datetime, timezone
from pathlib import Path

from flask import jsonify, render_template, request

log = logging.getLogger("aedelgard.tower")


def register_scars(app, _data_root=None):
    """Scars: list, ladder, moments, actions and the page."""
    @app.route("/api/scars")
    def api_scars():
        """THE BLESSING: scars (gates earned by failure) + the skill drafts
        they produced, each with its motivating scar. Drafts never ride the
        prompt until blessed here (or by the mind)."""
        from harness import graft, scars as _scars
        out = {"scars": [], "drafts": [], "max": _scars.MAX_SCARS}
        try:
            out["scars"] = _scars.list_scars()
        except Exception as e:
            log.debug("scars list failed: %s", e)
        try:
            out["drafts"] = graft.list_drafts()
        except Exception as e:
            log.debug("draft list failed: %s", e)
        return jsonify(out)

    @app.route("/api/scars/moments", methods=["GET"])
    def api_scars_moments():
        """THE REMEMBRANCES (tower/static/signal-scar-moments.js): the standing
        scars, each with the skill draft that waits on the person, and the scar
        predicates that fired after ?since=. The chat draws a fire as a
        remembrance and a scar it has not seen as a new scar to judge. A pure
        read; never 500s."""
        from harness import graft, scars as _scars
        out = {"now": datetime.now(timezone.utc).isoformat(), "scars": [], "fires": [], "scars_ok": False}
        try:
            drafts = {d.get("scar_id"): d.get("slug") for d in graft.list_drafts() if d.get("scar_id")}
        except Exception as e:
            log.debug("draft list failed: %s", e)
            drafts = {}
        try:
            out["scars"] = [dict(s, draft=drafts.get(s["id"])) for s in _scars.list_scars()]
            out["scars_ok"] = True
        except Exception as e:
            log.debug("scars list failed: %s", e)
        try:
            if _data_root is not None:
                out["fires"] = _scars.predicate_fires_since(_data_root(), request.args.get("since") or None)
        except Exception as e:
            log.debug("scar fires failed: %s", e)
        return jsonify(out)

    def _scar_ladder():
        """THE LADDER, AS DATA: correction -> pattern notice -> standing
        instruction (a scar) -> skill -> code guard. A pure build over what the
        body already keeps; the two rungs nothing records say so rather than
        showing an invented zero. One call, shared by the API and the page."""
        from harness import graft, scar_ladder, scars as _scars
        corrections = None
        try:
            from harness import palace as _palace, palace_map as _pm
            corrections = _pm.origin_count(_palace._palace_path(), "correction")
        except Exception as e:
            log.debug("correction count failed: %s", e)
        try:
            return scar_ladder.build(
                _scars.list_scars(),
                graft.list_drafts(),
                scar_ladder.blessed(),
                corrections=corrections,
                max_scars=_scars.MAX_SCARS,
            )
        except Exception as e:
            log.warning("scar ladder failed: %s", e)
        try:
            return scar_ladder.build([], [], [], max_scars=_scars.MAX_SCARS)
        except Exception:
            return scar_ladder.build([], [], [])

    @app.route("/api/scars/ladder", methods=["GET"])
    # The second rule is only so a write answers 405: /api/scars/<action> below
    # would otherwise swallow a POST to this path and answer its own 404.
    @app.route("/api/scars/ladder", methods=["POST", "PUT", "PATCH", "DELETE"])
    def api_scars_ladder():
        """The ladder as data. Read-only and never 500."""
        if request.method not in ("GET", "HEAD"):
            return jsonify({"error": "the ladder is read-only: GET only"}), 405
        return jsonify(_scar_ladder())

    @app.route("/api/scars/<action>", methods=["POST"])
    def api_scars_action(action):
        """Bless (DRAFT_x.md -> x.md) or dismiss (-> skills/_dismissed/) a
        draft. Human-clicked: the log line names the Tower as the hand."""
        from harness import graft
        if action not in ("bless", "dismiss"):
            return jsonify({"error": f"unknown action {action!r}"}), 404
        data = request.get_json(force=True, silent=True) or {}
        slug = (data.get("slug") or "").strip()
        if action == "bless":
            msg = graft.bless(slug, by="the human, via Tower > Scars")
        else:
            msg = graft.dismiss(slug, by="the human, via Tower > Scars",
                                reason=(data.get("reason") or "").strip()[:200])
        if msg.startswith("FAILED"):
            return jsonify({"error": msg}), 400
        return jsonify({"ok": True, "message": msg, "drafts": graft.list_drafts()})

    @app.route("/scars", methods=["GET"])
    def scars_page():
        """The escalation ladder, read-only: five rungs, each scar standing on
        the highest it has reached, and the cap that keeps scarcity honest.
        Read straight off the same build the API serves. Never 500s."""
        return render_template("scars.html", ladder=_scar_ladder())


def register_soul_principles(app, agent):
    """Read and write the soul's principles."""
    @app.route("/api/soul/principles", methods=["GET", "POST"])
    def api_soul_principles():
        """THE SCHOOLS, given their switch. GET lists the principle modules
        with their enabled state; POST {name, enabled} flips one in the
        manifest. Schools of practice switch; the Essence does not — this
        endpoint can only ever touch config/principles.json."""
        import json as _json
        from harness import principles as _pr
        cfg = Path(agent.memory.config_dir)
        mod_dir = cfg / _pr.MODULES_DIR
        manifest_path = cfg / _pr.MANIFEST_NAME

        if request.method == "POST":
            payload = request.get_json(silent=True) or {}
            name = str(payload.get("name", "")).removesuffix(".md").strip()
            if not name or not (mod_dir / f"{name}.md").is_file():
                return jsonify({"error": "unknown module"}), 404
            enabled_now = {m.stem for m in _pr.enabled_modules(cfg)}
            if payload.get("enabled"):
                enabled_now.add(name)
            else:
                enabled_now.discard(name)
            keep = {}
            try:
                keep = _json.loads(manifest_path.read_text(encoding="utf-8"))
                if not isinstance(keep, dict):
                    keep = {}
            except Exception:
                keep = {}
            keep["enabled"] = sorted(enabled_now)
            manifest_path.write_text(_json.dumps(keep, indent=2), encoding="utf-8")

        enabled = {m.stem for m in _pr.enabled_modules(cfg)}
        modules = []
        if mod_dir.is_dir():
            for f in sorted(mod_dir.glob("*.md")):
                title = f.stem
                try:
                    first = f.read_text(encoding="utf-8").lstrip().splitlines()[0]
                    if first.startswith("#"):
                        title = first.lstrip("# ").strip()
                except Exception:
                    pass
                meta = _pr.module_meta(f)
                modules.append({"name": f.stem, "title": title,
                                "enabled": f.stem in enabled,
                                "shelf": meta["shelf"], "grade": meta["grade"],
                                "provenance": meta["provenance"]})
        return jsonify({"modules": modules})
