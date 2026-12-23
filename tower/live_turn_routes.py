"""THE LIVE TRAIL'S ROUTES (harness/live_turns.py).

    GET /api/chat/live                  {"turns": [{"turn_id", "channel"}]}: foreground
                                        turns running now that no Tower send streams
    GET /api/chat/live/events?turn=<id> SSE: that turn's events from the start, then live,
                                        closed by {"type": "stream_ended"}

``tower/app.py`` is at its line ceiling, so these live here and
``register_next_ui`` registers them once. The page side is
``static/signal-live-turns.js``.
"""
from __future__ import annotations

import json
import time

from flask import Response, jsonify, request

from harness import live_turns

POLL_S = 0.25
PING_S = 15.0


def register_live_turns(app) -> None:
    @app.route("/api/chat/live")
    def api_chat_live():
        return jsonify({"turns": live_turns.live()})

    @app.route("/api/chat/live/events")
    def api_chat_live_events():
        turn_id = request.args.get("turn", "")

        def gen():
            sent, pinged = 0, time.time()
            while True:
                events, ended = live_turns.events_since(turn_id, sent)
                for ev in events or []:
                    yield "data: " + json.dumps(ev) + "\n\n"
                sent += len(events or [])
                if ended:
                    yield "data: " + json.dumps({"type": "stream_ended"}) + "\n\n"
                    return
                if time.time() - pinged >= PING_S:
                    pinged = time.time()
                    yield ": ping\n\n"
                time.sleep(POLL_S)

        return Response(gen(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
