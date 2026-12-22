"""THE ANSWER GRID'S DOORS — the Tower's side of harness/ask_grid.py.

    GET  /api/ask-grid/state
        every answered grid (by id: answers, held, sealed, follow-up), the
        vault corridors a grid can be filed under and the active heading
    POST /api/ask-grid/answer
        {"id", "title", "heading", "rows": [{"text", "answer"}], "note"}
        seals the answers (nothing when a row asks to explain) and answers with
        the one message the page then sends to the mind

Nothing here asks a model anything: sealing is the harness's own hand.
"""
from __future__ import annotations

from flask import jsonify, request

from harness import ask_grid, notarize


def _headings(data_root) -> list:
    names = [str(c.get("name") or c.get("slug") or "")
             for c in notarize.CompassStore(data_root).corridors()]
    names += [notarize.DEFAULT_HEADING]
    seen, out = set(), []
    for name in names:
        slug = notarize.normalize_heading(name)
        if name and slug not in seen:
            seen.add(slug)
            out.append(slug)
    return out


def register_ask_grid(app, data_root) -> None:
    @app.get("/api/ask-grid/state")
    def ask_grid_state():
        state = ask_grid.load_state(data_root)
        return jsonify({"ok": True, "grids": state["grids"], "headings": _headings(data_root),
                        "active": notarize.normalize_heading(None, data_root)})

    @app.post("/api/ask-grid/answer")
    def ask_grid_answer():
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            data = {}
        rows = data.get("rows") if isinstance(data.get("rows"), list) else []
        gid = str(data.get("id") or "").strip() or ask_grid.grid_id(
            [str(r.get("text", "")) for r in rows if isinstance(r, dict)])
        try:
            result = ask_grid.answer(data_root, gid, str(data.get("title") or "").strip(),
                                     str(data.get("heading") or "").strip(), rows,
                                     str(data.get("note") or ""))
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify({"ok": True, "id": gid, **result})
