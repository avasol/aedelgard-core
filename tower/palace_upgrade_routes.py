"""The palace upgrade, after the fact, in Tower (harness/palace_upgrade.py).

    GET  /api/palace/upgrade              marker, KG repair candidates, backups
    POST /api/palace/kg-repair            {"ids": [...]} make those current
    POST /api/palace/kg-repair/undo       reverse every repair in the ledger
    POST /api/palace/kg-repair/dismiss    "Leave as is": stop asking for these

The KG repair is never applied without the user's click; every change goes to
a ledger beside the upgrade backup. Drawn by tower/static/signal-palace-upgrade.js.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from flask import jsonify, request

DISMISSED = "kg_repair_dismissed.json"


def register_palace_upgrade(app, data_root_path: Path) -> None:
    from harness import palace_engine, palace_upgrade as pu

    def _palace() -> Path:
        return Path(os.environ.get("MEMPALACE_PATH") or Path(data_root_path) / "palace")

    def _kg() -> Path:
        return _palace().parent / pu.KG_FILE

    def _ledger_dir() -> Path:
        marker = palace_engine.read_marker(_palace()) or {}
        return Path(marker.get("backup") or _palace().parent / "backups")

    def _dismissed() -> set:
        try:
            return set(json.loads((_ledger_dir() / DISMISSED).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return set()

    @app.get("/api/palace/upgrade")
    def palace_upgrade_state():
        gone = _dismissed()
        flag = _palace() / pu.FAILED_FLAG
        return jsonify({
            "marker": palace_engine.read_marker(_palace()),
            "failed": json.loads(flag.read_text(encoding="utf-8")) if flag.is_file() else None,
            "kg_candidates": [c for c in pu.kg_candidates(_kg()) if c["id"] not in gone],
            "backups": pu.backups(_palace().parent),
            "ledger": (_ledger_dir() / pu.LEDGER).is_file(),
        })

    @app.post("/api/palace/kg-repair")
    def palace_kg_repair():
        ids = (request.get_json(silent=True) or {}).get("ids") or []
        if not isinstance(ids, list) or not ids:
            return jsonify({"error": "ids required"}), 400
        from mempalace.knowledge_graph import KnowledgeGraph
        kg = KnowledgeGraph(db_path=str(_kg()))
        try:
            done = pu.kg_apply(kg, _kg(), [str(i) for i in ids], _ledger_dir())
        finally:
            close = getattr(kg, "close", None)
            if callable(close):
                close()
        return jsonify({"repaired": done})

    @app.post("/api/palace/kg-repair/undo")
    def palace_kg_undo():
        return jsonify({"undone": pu.kg_undo(_kg(), _ledger_dir())})

    @app.post("/api/palace/kg-repair/dismiss")
    def palace_kg_dismiss():
        ids = (request.get_json(silent=True) or {}).get("ids") or []
        d = _ledger_dir()
        d.mkdir(parents=True, exist_ok=True)
        (d / DISMISSED).write_text(json.dumps(sorted(_dismissed() | {str(i) for i in ids})), encoding="utf-8")
        return jsonify({"ok": True})
