"""THE HELD THOUGHT'S ROUTES: the prompt buffer the Tower's harness tray shows.

    GET  /api/chat/buffer              the turn's state (running or ended), the
                                       held stack, drones still at work, and
                                       ``wake``: her own wake's hold
                                       (harness/wake_hold.py status)
    POST /api/chat/buffer              {"text", "images"?} hold a prompt (and the
                                       composer's screenshots) against the turn
                                       running now (none running: held as ready)
    POST /api/chat/buffer/attach       {"sha", "images"} add the composer's
                                       screenshots to a prompt already held
                                       (5 per prompt at most; the sha keeps
                                       the stamp of the thought as written)
    POST /api/chat/buffer/discard      {"sha"} or {"all": true}
    POST /api/chat/buffer/compose      {"shas": [...], "message": "...",
                                       "attached"?: n} take the
                                       named prompts and return the user message
                                       to send: insert when a message is given,
                                       carry when it is not, plus the held
                                       screenshots to send with it. 409 while
                                       their turn still runs, or when their
                                       screenshots plus the ``attached`` ones
                                       in the composer pass the 5-image cap.

The harness decides when a turn has ended (harness/prompt_buffer.py). Nothing
here asks a model anything. ``tower/app.py`` is at its line ceiling, so the
routes live here and ``register_next_ui`` registers them once.
"""
from __future__ import annotations

from pathlib import Path

from flask import jsonify, request

from harness import prompt_buffer as pb
from harness import wake_hold


def _drones_running() -> int:
    try:
        from harness import drone_service
        return int((drone_service.activity_snapshot() or {}).get("running", 0) or 0)
    except Exception:
        return 0


def register_buffer(app, agent, data_root: Path | str) -> None:
    buf = pb.PromptBuffer(Path(data_root) / "memory" / "prompt_buffer.json")
    app.extensions["prompt_buffer"] = buf

    def _state():
        turn_id = pb.running_turn(agent)
        wake = wake_hold.status(agent)
        return {"turn": {"running": bool(turn_id), "turn_id": turn_id},
                "held": buf.items(agent, hushed=wake["hold"]),
                "drones_running": _drones_running(),
                "wake": wake}

    @app.get("/api/chat/buffer")
    def buffer_state():
        return jsonify(_state())

    @app.post("/api/chat/buffer")
    def buffer_hold():
        data = request.get_json(silent=True) or {}
        turn_id, wake = pb.running_turn(agent), None
        hush = wake_hold.status(agent)
        if not turn_id and hush["hold"]:
            # Held for her own wake: bound to its turn when one runs, and sealed
            # while the hold lasts (harness/wake_hold.py).
            own = wake_hold.self_turn(agent)
            turn_id, wake = (own[0] if own else None), (hush["kind"] or "Wake")
        try:
            item = buf.hold(data.get("text") or "", turn_id, images=data.get("images"), wake=wake)
        except pb.HoldRefused as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"held": item["sha"], **_state()})

    @app.post("/api/chat/buffer/attach")
    def buffer_attach():
        data = request.get_json(silent=True) or {}
        try:
            buf.attach(str(data.get("sha") or ""), data.get("images"))
        except pb.HoldRefused as e:
            return jsonify({"error": str(e)}), 409
        return jsonify(_state())

    @app.post("/api/chat/buffer/discard")
    def buffer_discard():
        data = request.get_json(silent=True) or {}
        if data.get("all"):
            buf.discard_all()
        elif not buf.discard(str(data.get("sha") or "")):
            return jsonify({"error": "That held prompt is already gone."}), 404
        return jsonify(_state())

    @app.post("/api/chat/buffer/compose")
    def buffer_compose():
        data = request.get_json(silent=True) or {}
        shas = data.get("shas") or []
        if not isinstance(shas, list):
            return jsonify({"error": "shas must be a list"}), 400
        try:
            try:
                attached = max(0, int(data.get("attached") or 0))
            except (TypeError, ValueError):
                attached = 0
            taken = buf.take([str(s) for s in shas], agent, attached=attached,
                             hushed=wake_hold.status(agent)["hold"])
        except pb.HoldRefused as e:
            return jsonify({"error": str(e)}), 409
        return jsonify({"message": pb.compose(taken, str(data.get("message") or "")),
                        "images": [i for t in taken for i in t.get("images") or []],
                        "sent": [t["sha"] for t in taken], **_state()})
