"""The palace: search, graph, diary, statistics, the page and the map.

Moved out of ``tower/app.py::create_tower`` unchanged; ``create_tower`` calls the
register functions below and hands each the helpers it reads.
"""
import asyncio
import logging
from pathlib import Path

from flask import jsonify, render_template, request

log = logging.getLogger("aedelgard.tower")


def register_palace(app, agent, scheduler):
    """Palace search, knowledge graph and diary; the page and the map routes."""
    # ── Local memory surfaces (the moral center, local edition) ──
    # These call the SAME tool implementations the agent itself uses
    # (harness.tools.execute_tool) — one code path, zero drift. Palace, KG,
    # and diary all live on THIS machine's disk; nothing leaves it.
    def _run_tool(name: str, inputs: dict, timeout: int = 60):
        from harness.tools import execute_tool
        if scheduler and scheduler._loop and scheduler._loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(
                execute_tool(name, inputs, memory_manager=agent.memory),
                scheduler._loop,
            )
            return fut.result(timeout=timeout)
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                execute_tool(name, inputs, memory_manager=agent.memory))
        finally:
            loop.close()

    @app.route("/api/palace/search", methods=["POST"])
    def api_palace_search():
        d = request.get_json(silent=True) or {}
        q = (d.get("query") or "").strip()
        if not q:
            return jsonify({"error": "empty query"}), 400
        try:
            k = max(1, min(int(d.get("k", 8)), 200))
            return jsonify({"result": _run_tool("palace_search", {
                "query": q, "k": k,
                "include_stale": bool(d.get("include_stale", False))})})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/palace/kg", methods=["POST"])
    def api_palace_kg():
        d = request.get_json(silent=True) or {}
        try:
            inputs = {}
            for key in ("subject", "predicate", "object"):
                v = (d.get(key) or "").strip() if d.get(key) else None
                if v:
                    inputs[key] = v
            return jsonify({"result": _run_tool("palace_kg_query", inputs)})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/palace/diary", methods=["GET", "POST"])
    def api_palace_diary():
        try:
            d = request.get_json(silent=True) or {}
            n = max(1, min(int(d.get("last_n") or request.args.get("last_n", 10)), 200))
            return jsonify({"result": _run_tool("palace_diary_read", {"last_n": n})})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # ── THE PALACE, WALKED (/palace) — a 3D map of the mind's own memory ──
    # Read-only by construction: harness.palace_map opens chroma.sqlite3 and
    # the knowledge graph `mode=ro`, and asks the collection only for vectors
    # and nearest neighbours. Nothing here files, retires or heals a drawer.
    @app.route("/palace")
    def palace_page():
        # Plug-ins are discovered, never listed: dropping tower/static/palace-<name>.js
        # in is the whole installation (docs/SPEC_palace_convoy.md §0).
        # The Dreams arcs stay out while Steward & Dreamer are switched off.
        from harness.steward_dreamer import switched_on
        hidden = {"palace-3d.js"} | (set() if switched_on() else {"palace-dreams.js"})
        plugins = sorted(p.name for p in Path(app.static_folder).glob("palace-*.js")
                         if p.name not in hidden)
        return render_template("palace.html", plugins=plugins)

    def _palace_map_call(fn, *args, vectors=False, **kw):
        from harness import palace as _palace, palace_map as _pm
        try:
            if vectors:
                kw["col"] = _palace._drawers_collection()
            return jsonify(getattr(_pm, fn)(_palace._palace_path(), *args, **kw))
        except Exception as e:
            log.warning("palace map %s failed: %s", fn, e)
            return jsonify({"error": f"{type(e).__name__}: {e}"}), 500

    @app.route("/api/palace/map", methods=["GET"])
    def api_palace_map():
        from harness import palace as _palace
        kg = _palace._kg_path() or str(Path.home() / ".mempalace" / "knowledge_graph.sqlite3")
        return _palace_map_call("overview", kg)

    @app.route("/api/palace/room", methods=["GET"])
    def api_palace_room():
        wing, room = request.args.get("wing", ""), request.args.get("room", "")
        if not wing or not room:
            return jsonify({"error": "wing and room are required"}), 400
        return _palace_map_call("room", wing, room, vectors=True)

    @app.route("/api/palace/drawer", methods=["GET"])
    def api_palace_drawer():
        did = request.args.get("id", "")
        if not did:
            return jsonify({"error": "id is required"}), 400
        resp = _palace_map_call("drawer", did, vectors=True)
        if not isinstance(resp, tuple) and resp.get_json() is None:
            return jsonify({"error": "no such drawer"}), 404
        return resp

    @app.route("/api/palace/locate", methods=["GET"])
    def api_palace_locate():
        ids = [i for i in request.args.get("ids", "").split(",") if i]
        return _palace_map_call("locate", ids)

    @app.route("/api/palace/corridors", methods=["GET"])
    def api_palace_corridors():
        return _palace_map_call("corridors")

    @app.route("/api/palace/corridor", methods=["GET"])
    def api_palace_corridor():
        name = request.args.get("name", "")
        if not name:
            return jsonify({"error": "name is required"}), 400
        return _palace_map_call("corridor", name)

    @app.route("/api/palace/timeline", methods=["GET"])
    def api_palace_timeline():
        return _palace_map_call("timeline")

    @app.route("/api/palace/find", methods=["GET"])
    def api_palace_find():
        return _palace_map_call("find", request.args.get("q", ""))

    @app.route("/api/palace/taxonomy", methods=["GET", "POST"])
    def api_palace_taxonomy():
        try:
            return jsonify({"result": _run_tool("palace_taxonomy", {})})
        except Exception as e:
            return jsonify({"error": str(e)}), 500


def _count_chroma_rows(db, tables, result) -> None:
    """Fill drawers/closets from chroma.sqlite3 (embeddings → segments → collections)."""
    if not {"collections", "segments", "embeddings"} <= set(tables):
        return
    # 3.12 bookkeeping rows (registry, sentinels) are not drawers.
    from harness.palace_map import NOT_BOOKKEEPING
    colls = {row[0]: row[1] for row in db.execute("SELECT id, name FROM collections")}
    segs = {row[0]: row[1] for row in db.execute("SELECT id, collection FROM segments")}
    count_sql = ("SELECT COUNT(*) FROM embeddings x WHERE x.segment_id = ?"
                 + (" AND " + NOT_BOOKKEEPING if "embedding_metadata" in tables else ""))
    for seg_id, coll_id in segs.items():
        n = db.execute(count_sql, (seg_id,)).fetchone()[0]
        cname = colls.get(coll_id, "")
        if "journal" in cname or "closet" in cname:
            result["closets"] += n
        else:
            result["drawers"] += n


def _stats_warn(exc) -> None:
    import logging as _log
    _log.getLogger("tower.app").warning(f"palace-stats error: {exc}")


def register_palace_stats(app):
    """Palace statistics."""
    from harness import palace_io

    @app.route("/api/palace-stats", methods=["GET"])
    def api_palace_stats():
        """MemPalace capacity snapshot — read-only SQLite, no model calls.

        Returns:
          drawers          — documents in the main palace collection
          closets          — daily-log closets (journal collection)
          kg_active        — active KG triples
          kg_total         — all KG triples including expired
          chroma_mb        — size of chroma.sqlite3 in MB
          hnsw_mb          — size of the HNSW index directory in MB
          palace_mb        — total palace directory size in MB
          queue_pending    — unflushed embeddings_queue depth (SQLite→HNSW flush lag)
          hnsw_capacity_pct — drawers / 2_000_000 (practical HNSW limit) × 100
          chroma_warn      — bool, chroma_mb > 800
          queue_warn       — bool, queue_pending > 1000
        """
        import os as _os, sqlite3 as _sqlite3
        HNSW_PRACTICAL_LIMIT = 2_000_000

        palace_path = _os.environ.get(
            "MEMPALACE_PATH",
            str(__import__("pathlib").Path.home() / ".mempalace" / "palace"))
        chroma_db   = _os.path.join(palace_path, "chroma.sqlite3")
        kg_db       = _os.path.join(_os.path.dirname(palace_path), "knowledge_graph.sqlite3")

        result = {
            "drawers": 0, "closets": 0,
            "kg_active": 0, "kg_total": 0,
            "chroma_mb": 0.0, "hnsw_mb": 0.0, "palace_mb": 0.0,
            "queue_pending": 0, "queue_sync_threshold": 1000,
            "hnsw_capacity_pct": 0.0,
            "chroma_warn": False, "queue_warn": False,
        }
        try:
            if _os.path.exists(chroma_db):
                # LOCK ONLY the chroma.sqlite3 reads (Part 3): the os.walk
                # passes below must never run while the palace lock is held.
                with palace_io.LOCK:
                    db = _sqlite3.connect(f"file:{chroma_db}?mode=ro", uri=True,
                                          timeout=5.0, check_same_thread=False)
                    try:
                        rows = db.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                        tables = {r[0] for r in rows}
                        # Chroma schema: embeddings.segment_id → segments.collection → collections.name
                        # (no collection_id column on embeddings — must join via segments)
                        _count_chroma_rows(db, tables, result)
                        from harness.palace_hnsw_guard import (
                            read_palace_queue_pending, read_palace_sync_threshold)
                        result["queue_pending"] = read_palace_queue_pending(db, tables, chroma_db)
                        result["queue_sync_threshold"] = read_palace_sync_threshold(db, tables)
                    finally:
                        db.close()
                result["chroma_mb"] = round(_os.path.getsize(chroma_db) / 1e6, 1)
        except Exception as exc:
            _stats_warn(exc)  # an unreadable DB must not silence the size report
        try:

            # HNSW index lives in subdirectories alongside chroma.sqlite3
            hnsw_bytes = 0
            if _os.path.isdir(palace_path):
                for dirpath, _dirs, files in _os.walk(palace_path):
                    for fn in files:
                        if fn.endswith((".bin", ".pkl")):
                            try:
                                hnsw_bytes += _os.path.getsize(
                                    _os.path.join(dirpath, fn))
                            except OSError:
                                pass
            result["hnsw_mb"] = round(hnsw_bytes / 1e6, 1)

            # KG triples
            if _os.path.exists(kg_db):
                kg = _sqlite3.connect(f"file:{kg_db}?mode=ro", uri=True,
                                      timeout=5.0, check_same_thread=False)
                try:
                    result["kg_total"] = kg.execute(
                        "SELECT COUNT(*) FROM triples").fetchone()[0]
                    result["kg_active"] = kg.execute(
                        "SELECT COUNT(*) FROM triples WHERE valid_to IS NULL"
                    ).fetchone()[0]
                finally:
                    kg.close()

            # Total palace dir size
            total_bytes = 0
            if _os.path.isdir(palace_path):
                for dirpath, _dirs, files in _os.walk(palace_path):
                    for fn in files:
                        try:
                            total_bytes += _os.path.getsize(
                                _os.path.join(dirpath, fn))
                        except OSError:
                            pass
            result["palace_mb"] = round(total_bytes / 1e6, 1)

            result["hnsw_capacity_pct"] = round(
                result["drawers"] / HNSW_PRACTICAL_LIMIT * 100, 2)
            result["chroma_warn"] = result["chroma_mb"] > 800
            result["queue_warn"] = result["queue_pending"] > result["queue_sync_threshold"]

        except Exception as exc:
            _stats_warn(exc)

        return jsonify(result)
