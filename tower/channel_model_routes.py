"""THE CHANNEL'S OWN BRAIN in the Tower (harness/channel_models.py).

    GET  /api/channel-models
        {"chosen": {"<channel>": "<model>"}, "tower": {...}, "models": [...]}
        chosen = what the router uses (env + Tower), tower = the Tower's own
        picks, models = the chat models the brain's provider can serve,
        seen = channels that ran a turn lately (cost ledger), newest first.

    POST /api/channel-models
        {"channel": "100000000000000001", "model": "gemini-4-hydrogen"}
        {"channel": "100000000000000001", "model": null}   back to the brain

"""
from __future__ import annotations

from pathlib import Path

from flask import Flask, jsonify, request


def register_channel_models(app: Flask, agent, data_root: Path) -> None:
    from harness import channel_models

    if agent is not None:
        agent.channel_models = channel_models.load(data_root)

    def _offered():
        return channel_models.model_options(agent, data_root)[0]

    def _seen():
        """Channels that ran a turn lately (the cost ledger), newest first."""
        from harness import cost_ledger
        mem = getattr(getattr(agent, "memory", None), "memory_dir", None)
        out = []
        for row in cost_ledger.recent(mem, 2000) if mem else []:
            if row["channel"] and row["channel"] not in out:
                out.append(row["channel"])
        return out

    @app.get("/api/channel-models")
    def api_channel_models():
        if agent is None:
            return jsonify({"error": "Agent not available"}), 503
        return jsonify({"chosen": channel_models.all_for(agent),
                        "tower": channel_models.load(data_root),
                        "models": _offered(),
                        "seen": _seen()})

    @app.post("/api/channel-models")
    def api_channel_models_set():
        if agent is None:
            return jsonify({"error": "Agent not available"}), 503
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "A JSON body is required."}), 400
        channel = payload.get("channel")
        model = payload.get("model")
        if not isinstance(channel, str) or not channel.strip():
            return jsonify({"error": "channel must be a channel id."}), 400
        if model is not None and (not isinstance(model, str)
                                  or model not in {m["id"] for m in _offered()}):
            return jsonify({"error": "model must be null or a model your brain's "
                                     "provider can serve."}), 400
        chosen = channel_models.load(data_root)
        if model is None:
            chosen.pop(channel.strip(), None)
        else:
            chosen[channel.strip()] = model
        channel_models.save(data_root, chosen)
        agent.channel_models = chosen
        return jsonify({"chosen": channel_models.all_for(agent), "tower": chosen})
