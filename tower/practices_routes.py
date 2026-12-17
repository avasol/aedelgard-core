"""SHELVES (harness/practices.py): read, tick and run practices from the Tower.

    GET  /api/practices
        every shelf and its practices: the whole file text (so the person reads
        exactly what they tick), its flags, its tick ('ticked', 'unticked' or
        'changed'), this month's spend, and the run log
    POST /api/practices/tick   {"id": "...", "ticked": true, "hash": "<sha256>"}
        a tick names the text the person read; a stale hash is refused (409)
    POST /api/practices/run    {"id": "..."}
        run a ticked practice now, inside its flags (202; the run log has it)

``tower/app.py`` is at its line ceiling, so these routes live here and
``tower/scheduler_routes.py`` registers them.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from flask import Flask, jsonify, request


def _data_root(scheduler):
    return Path(scheduler.agent.memory.memory_dir).parent


def shelves_view(data_root) -> dict:
    from harness import practices as pr
    state = pr.read_state(data_root)
    log = pr.runs(data_root, limit=200)
    shelves = {}
    for p in pr.discover(data_root):
        shelf = shelves.setdefault(p["shelf"], {
            "id": p["shelf"],
            "title": pr.SHELVES.get(p["shelf"], {}).get("title", p["shelf"].capitalize()),
            "tag": pr.SHELVES.get(p["shelf"], {}).get("tag", ""),
            "practices": [],
        })
        row = {k: v for k, v in p.items() if k != "path"}
        row["tick"] = pr.tick_state(p, state)
        row["usd_this_month"] = pr.month_spend(data_root, p["channel"])
        row["last"] = next((r for r in log if r.get("id") == p["id"]
                            and r.get("outcome") not in ("ticked", "unticked")), None)
        shelf["practices"].append(row)
    order = list(pr.SHELVES) + sorted(k for k in shelves if k not in pr.SHELVES)
    return {"shelves": [shelves[k] for k in order if k in shelves],
            "runs": log[:40],
            "own_folder": str(Path(data_root) / "practices")}


def register_practices_routes(app: Flask, scheduler) -> None:
    """Register the Shelves routes on ``app``."""

    def ready():
        return scheduler is not None and getattr(scheduler, "agent", None) is not None

    @app.get("/api/practices")
    def api_practices():
        if not ready():
            return jsonify({"error": "Scheduler not available"}), 503
        return jsonify(shelves_view(_data_root(scheduler)))

    @app.post("/api/practices/tick")
    def api_practices_tick():
        if not ready():
            return jsonify({"error": "Scheduler not available"}), 503
        from harness import practices as pr
        body = request.get_json(silent=True) or {}
        pid, ticked = body.get("id"), body.get("ticked")
        if not isinstance(pid, str) or not isinstance(ticked, bool):
            return jsonify({"error": "id (text) and ticked (true or false) are required."}), 400
        try:
            pr.set_tick(_data_root(scheduler), pid, ticked, body.get("hash"))
        except KeyError:
            return jsonify({"error": "No such practice."}), 404
        except ValueError as e:
            return jsonify({"error": str(e)}), 409
        return jsonify(shelves_view(_data_root(scheduler)))

    @app.post("/api/practices/run")
    def api_practices_run():
        if not ready():
            return jsonify({"error": "Scheduler not available"}), 503
        from harness import practices as pr
        body = request.get_json(silent=True) or {}
        root = _data_root(scheduler)
        practice = pr.find(root, body.get("id")) if isinstance(body.get("id"), str) else None
        if practice is None:
            return jsonify({"error": "No such practice."}), 404
        if pr.is_running(practice["id"]):
            return jsonify({"error": "Already running."}), 409
        if pr.tick_state(practice, pr.read_state(root)) != "ticked":
            return jsonify({"error": "Tick it first: only a ticked practice runs."}), 409
        loop = getattr(scheduler, "_loop", None)
        if loop is None:
            return jsonify({"error": "The scheduler is not running."}), 503
        asyncio.run_coroutine_threadsafe(pr.run(scheduler, practice, root, why="run now, by you"), loop)
        return jsonify({"started": practice["id"]}), 202
