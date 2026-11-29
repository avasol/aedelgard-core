"""THE PERSON'S HAND ON A RECALLED MEMORY (tower/static/remembered.js).

A reply shows the memories it drew on. From there the person can read one in
full and correct it without leaving the conversation:

    GET  /api/recall/summary       which recent turns recalled which drawers
                                   (ids only), in one fetch for the whole chat
    GET  /api/recall/drawer?id=    one memory in full: its words and where it is
                                   filed. Read-only, and without the vector
                                   neighbourhood the palace viewer asks for.
    POST /api/recall/retire        {"id", "reason"}   set it aside: retired to
                                   history, out of recall, kept for audit.
    POST /api/recall/update        {"id", "content"}  file the corrected words
                                   in the same room; the old drawer is marked
                                   superseded only once the new one is filed.

The two writes are the person's act, so they pass the same guard as an approval
verdict (this machine, same origin, the per-boot token on the chat pages). They
call the same functions the mind's own tools call (palace.retire_drawer,
palace.supersede_drawer), always by exact drawer id: nothing is matched by
meaning here.

``tower/app.py`` is at its line ceiling, so the routes live here and
``register_next_ui`` registers them once.
"""
from __future__ import annotations

import asyncio
import logging

from flask import jsonify, request

log = logging.getLogger("aedelgard.tower")

_REASON_CAP = 200
_CONTENT_CAP = 8000
_SUMMARY_CAP = 2000   # recall records read for the summary, newest first
_BY = "by the person, in the conversation"
_CARD_KEYS = ("id", "wing", "room", "hall", "status", "date", "source", "text",
              "truncated", "origin", "confidence", "superseded_by")


def register_recall(app, agent, scheduler) -> None:
    @app.route("/api/recall/summary", methods=["GET"])
    def api_recall_summary():
        """{turn: [drawer ids, in recall order]} for recent days: one fetch tells
        the chat which replies drew on memory, as /api/cascade/summary does for
        actions. Ids only; a turn that recalled nothing is absent."""
        channel = request.args.get("channel", "tower")
        try:
            days = min(int(request.args.get("days", "14")), 31)
        except ValueError:
            days = 14
        try:
            ledger = getattr(agent, "recall", None)
            records = ledger.recent(channel, days=days, limit=_SUMMARY_CAP) if ledger is not None else []
        except Exception:
            log.warning("recall summary read failed", exc_info=True)
            records = []
        turns: dict = {}
        ordered = sorted((r for r in records if isinstance(r, dict)),
                         key=lambda r: (str(r.get("ts") or ""), r.get("seq") or 0))
        for rec in ordered:
            ids = turns.setdefault(str(rec.get("turn")), [])
            for hit in rec.get("hits") or []:
                did = hit.get("id") if isinstance(hit, dict) else None
                if did is not None and str(did) not in ids:
                    ids.append(str(did))
        return jsonify({"turns": {t: ids for t, ids in turns.items() if ids}})

    def run(coro, timeout: int = 120):
        """Run a palace coroutine from a request thread: on the body's own loop
        when it is running (as the tools do), else on a short-lived one."""
        loop = getattr(scheduler, "_loop", None)
        if loop is not None and loop.is_running():
            return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=timeout)
        own = asyncio.new_event_loop()
        try:
            return own.run_until_complete(coro)
        finally:
            own.close()

    def read(drawer_id: str):
        from harness import palace, palace_map
        return palace_map.drawer(palace._palace_path(), drawer_id)

    @app.route("/api/recall/drawer", methods=["GET"])
    def api_recall_drawer():
        did = request.args.get("id", "")
        if not did:
            return jsonify({"error": "id is required"}), 400
        try:
            d = read(did)
        except Exception as e:
            log.warning("recall drawer read failed: %s", e)
            return jsonify({"error": f"{type(e).__name__}: {e}"}), 500
        if d is None:
            return jsonify({"error": "no such memory"}), 404
        return jsonify({k: d.get(k) for k in _CARD_KEYS})

    def guarded_drawer():
        """(drawer id, data, None) for a guarded write, or (None, None, refusal)."""
        from tower.keychain_routes import approval_guard
        refused = approval_guard(app)
        if refused is not None:
            return None, None, refused
        data = request.get_json(force=True, silent=True) or {}
        did = str(data.get("id") or "").strip()
        if not did:
            return None, None, (jsonify({"error": "id is required"}), 400)
        return did, data, None

    @app.route("/api/recall/retire", methods=["POST"])
    def api_recall_retire():
        from harness import palace
        did, data, refusal = guarded_drawer()
        if refusal is not None:
            return refusal
        why = str(data.get("reason") or "").strip()[:_REASON_CAP]
        if not why:
            return jsonify({"error": "Say why it is wrong, so the reason is kept with it."}), 400
        try:
            msg = run(palace.retire_drawer(old_query="", reason=f"{why} ({_BY})", drawer_id=did))
        except Exception as e:
            log.warning("recall retire failed: %s", e)
            return jsonify({"error": f"{type(e).__name__}: {e}"}), 500
        if not str(msg).startswith("Retired to history"):
            return jsonify({"error": str(msg)}), 404 if "not found" in str(msg) else 500
        return jsonify({"ok": True, "id": did, "status": "historical"})

    @app.route("/api/recall/update", methods=["POST"])
    def api_recall_update():
        from harness import palace
        did, data, refusal = guarded_drawer()
        if refusal is not None:
            return refusal
        content = str(data.get("content") or "").strip()[:_CONTENT_CAP]
        if not content:
            return jsonify({"error": "Write what it should say."}), 400
        try:
            old = read(did)
            if old is None:
                return jsonify({"error": "no such memory"}), 404
            msg = run(palace.supersede_drawer(
                old_query="", new_content=content, drawer_id=did,
                wing=old.get("wing") or palace.DEFAULT_WING, room=old.get("room")))
        except Exception as e:
            log.warning("recall update failed: %s", e)
            return jsonify({"error": f"{type(e).__name__}: {e}"}), 500
        if "superseded old drawer" not in str(msg):
            # the correction was not filed (or the old drawer could not be
            # marked): say so, never report a change that did not happen
            return jsonify({"error": str(msg)}), 409
        return jsonify({"ok": True, "id": did, "status": "superseded"})
