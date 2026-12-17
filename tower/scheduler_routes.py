"""THE RHYTHMS (Steward vs Dreamer): one switchboard for the quiet hours.

    POST /api/scheduler/rhythms
        {"steward_enabled": false}            chores keep quiet
        {"dreamer_enabled": false}            no more off-duty threads
        {"steward_enabled": true,
         "dreamer_enabled": false}            either or both, independently
        {"steward_model": "claude-haiku-5-5"} the model a rhythm's ticks run on
        {"dreamer_model": null}               back to the brain's own model
        {"heartbeat_model": "claude-haiku-5-5"} same, for the heartbeat tick

    GET /api/scheduler/rhythms
        the whole Steward & Dreamer screen (harness/rhythms_panel.py): what each
        rhythm is and gives, its brief, model, spend, and the models on offer

The two rhythms are separate toggles on one scheduler (``STEWARD_TIMES`` for
silent housekeeping, ``REFLECTION_TIMES`` for the dreamer), so the panel that
shows them should be able to turn either one off without touching the other.
Anything that is not an explicit JSON boolean is refused: ``bool("false")`` is
True, and a rhythm is not something to guess at from a string.

``tower/app.py`` is at its line ceiling, so this route lives here and
``tower/next_ui.py`` registers it alongside the other split-out route modules.
Reading the current state stays on the existing ``GET /api/scheduler``; this
route answers with the same status dict after the change.
"""
from __future__ import annotations

from pathlib import Path

from flask import Flask, jsonify, request

RHYTHM_KEYS = ("steward_enabled", "dreamer_enabled")
MODEL_KEYS = ("steward_model", "dreamer_model", "heartbeat_model")


def _data_root(scheduler):
    return Path(scheduler.agent.memory.memory_dir).parent


# Routes that only serve Steward & Dreamer. With the master switch off
# (harness/steward_dreamer.switched_on) they answer 404, like any absent door.
SWITCHED_ROUTES = ("/api/scheduler/rhythms", "/api/dreams", "/api/recall/dreams")


def register_scheduler_routes(app: Flask, scheduler) -> None:
    """Register the scheduler's rhythm switchboard on ``app``."""

    @app.before_request
    def steward_dreamer_switched_off():
        from harness.steward_dreamer import switched_on
        if request.path in SWITCHED_ROUTES and not switched_on():
            return jsonify({"error": "Steward & Dreamer are switched off on this body.",
                            "steward_dreamer": False}), 404
        return None

    from tower.practices_routes import register_practices_routes
    register_practices_routes(app, scheduler)  # SHELVES: read, tick and run practices

    @app.context_processor
    def steward_dreamer_flag():
        """Pages hide every trace of Steward & Dreamer while the switch is off."""
        from harness.steward_dreamer import switched_on
        return {"steward_dreamer": switched_on()}

    @app.get("/api/scheduler/rhythms")
    def api_scheduler_rhythms_panel():
        if not scheduler or getattr(scheduler, "agent", None) is None:
            return jsonify({"error": "Scheduler not available"}), 503
        from harness import rhythms_panel
        return jsonify(rhythms_panel.panel(scheduler, _data_root(scheduler)))

    @app.post("/api/scheduler/rhythms")
    def api_scheduler_rhythms():
        if not scheduler:
            return jsonify({"error": "Scheduler not available"}), 503

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not payload:
            return jsonify({"error": "A JSON body with at least one rhythm is required."}), 400

        changes = {}
        for key in RHYTHM_KEYS:
            if key not in payload:
                continue
            value = payload[key]
            if not isinstance(value, bool):
                return jsonify({"error": f"{key} must be true or false."}), 400
            changes[key] = value

        # A model is null (the brain's own) or one the brain's provider can serve.
        if any(key in payload for key in MODEL_KEYS):
            offered = set()
            if getattr(scheduler, "agent", None) is not None:
                from harness import rhythms_panel
                offered = {m["id"] for m in
                           rhythms_panel.model_options(scheduler.agent, _data_root(scheduler))[0]}
            for key in MODEL_KEYS:
                if key not in payload:
                    continue
                value = payload[key]
                if value is not None and (not isinstance(value, str) or value not in offered):
                    return jsonify({"error": f"{key} must be null or a model your brain's "
                                             "provider can serve."}), 400
                changes[key] = value

        if not changes:
            return jsonify({"error": "No known rhythm in the request: "
                                     + ", ".join(RHYTHM_KEYS + MODEL_KEYS)}), 400

        scheduler.set_rhythms(**changes)
        return jsonify(scheduler.get_status())
