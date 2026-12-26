"""Scars: the scar list and ladder, scar actions, the scars page.

Moved out of ``tower/app.py::create_tower`` unchanged; ``create_tower`` calls the
register functions below and hands each the helpers it reads.
"""
import logging
from datetime import datetime, timezone

from flask import jsonify, render_template, request

log = logging.getLogger("aedelgard.tower")


def register_scars(app, _data_root=None):
    """Scars: list, ladder, moments, review, actions and the page."""
    if _data_root is not None:
        from tower.scar_review_routes import register_scar_review
        register_scar_review(app, _data_root)

    @app.route("/api/scars")
    def api_scars():
        """THE BLESSING: scars (gates earned by failure) + the skill drafts
        they produced, each with its motivating scar, + each scar's evidence
        (harness/evidence.py). Drafts never ride the prompt until blessed here
        (or by the mind)."""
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
        try:  # EVIDENCE: what each scar caught, and whether corrections stopped
            if _data_root is not None:
                from harness import evidence
                out["evidence"] = {r["id"]: r for r in evidence.scar_evidence(_data_root())}
        except Exception as e:
            log.debug("scar evidence failed: %s", e)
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

    def _judged_by_blessing(scar):
        """Blessing a scar's skill is a verdict on the scar, when a person gave it."""
        from tower.keychain_routes import approval_token_valid
        if _data_root is None or not approval_token_valid(app):
            return
        try:
            from harness import scar_review
            scar_review.record(_data_root(), scar["id"], "skill", scar["text"], by="the human, via Tower > Scars")
        except Exception as e:
            log.debug("verdict after a blessing not kept: %s", e)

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
            judged = next((d["scar"] for d in graft.list_drafts() if d["slug"] == slug and d["scar"]), None)
            msg = graft.bless(slug, by="the human, via Tower > Scars")
            if judged and not msg.startswith("FAILED"):
                _judged_by_blessing(judged)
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
