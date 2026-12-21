"""Acceptance tests — E3 Economy report & /api/economy scar telemetry integration.

Verifies harness/economy.py::report() exposes the "scars" key alongside
"adjudicator", returning None when no scars/predicate events exist and the
structured scar_telemetry dict when active scars or predicate events exist.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from flask import Flask

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import economy  # noqa: E402
from tower.economy_routes import register_economy_routes  # noqa: E402


def test_economy_report_scars_none_when_empty(tmp_path):
    rep = economy.report(tmp_path, today=date(2026, 11, 30))
    assert "scars" in rep
    assert rep["scars"] is None


def test_economy_report_includes_scar_telemetry_and_proposals(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir(parents=True)
    (cfg / "SCARS.md").write_text(
        "# Scar Tissue\n\n"
        "- [S001 | 2026-08-01 | 🧭 core] Old scar -> check A\n"
        "- [S004 | 2026-11-20 | 🧭 core] Active scar -> check B\n",
        encoding="utf-8",
    )
    (cfg / "scar_predicates.json").write_text(json.dumps({"predicates": [
        {"scar_id": "S001", "command_regex": "x", "check_cmd": ["true"]}]}), encoding="utf-8")
    adj_dir = tmp_path / "memory" / "adjudicator"
    adj_dir.mkdir(parents=True)
    rows = [
        {"ts": f"2026-11-30T0{i}:00:00+00:00", "kind": "scar_predicate", "scar_id": "S004", "denied": True, "would_deny": False}
        for i in range(1, 6)
    ]
    (adj_dir / "2026-11-30.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n",
        encoding="utf-8",
    )

    rep = economy.report(tmp_path, today=date(2026, 11, 30))
    sc = rep["scars"]
    assert sc is not None
    assert sc["active_count"] == 2
    assert sc["fires_total"] == 5
    assert sc["denied_total"] == 5
    assert sc["proposals"]["graft"] == ["S004"]
    assert sc["proposals"]["retire"] == ["S001"]


def test_api_economy_route_exposes_scars_telemetry(tmp_path):
    (tmp_path / "memory").mkdir(parents=True)
    (tmp_path / "config").mkdir(parents=True)
    (tmp_path / "config" / "SCARS.md").write_text(
        "# Scar Tissue\n\n- [S004 | 2026-11-20 | 🧭 core] Privacy check -> run tests\n",
        encoding="utf-8",
    )
    app = Flask(__name__)
    fake_agent = SimpleNamespace(memory=SimpleNamespace(memory_dir=str(tmp_path / "memory")))
    register_economy_routes(app, fake_agent)

    client = app.test_client()
    resp = client.get("/api/economy")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "scars" in data
    assert data["scars"]["active_count"] == 1
    assert data["scars"]["scars"][0]["id"] == "S004"
