"""Acceptance tests for Job 1: Full-Harness Live Aggregation in harness/workspace_live.py and tower/next_ui.py."""
from __future__ import annotations

import json
from pathlib import Path

from flask import Flask

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = ROOT / "tower" / "templates"
STATIC_DIR = ROOT / "tower" / "static"


def _seed_full_harness(tmp_path: Path) -> None:
    cfg = tmp_path / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "SOUL.md").write_text("# SOUL.md\nCalm, sovereign, and direct.\n", encoding="utf-8")
    (cfg / "MEMORY.md").write_text("# MEMORY.md\nLocal-first architecture.\n", encoding="utf-8")
    (cfg / "SCARS.md").write_text(
        "# SCARS\n- [S001 | 2026-09-20 | corridor: aedelgard] Verify shape at destination.\n"
        "- [S006 | 2026-11-05 | corridor: tower-layout] Confirm instrument in play.\n",
        encoding="utf-8",
    )
    (cfg / "scars.json").write_text(
        json.dumps([
            {"id": "S001", "corridor": "aedelgard", "text": "Verify shape at destination."},
            {"id": "S006", "corridor": "tower-layout", "text": "Confirm instrument in play."},
        ]),
        encoding="utf-8",
    )

    skills_dir = tmp_path / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)
    (skills_dir / "drone-dispatch.md").write_text("# Skill: drone-dispatch\nDispatch worker drones safely.\n", encoding="utf-8")
    (skills_dir / "mind-release.md").write_text("# Skill: mind-release\nRelease mind bundle cleanly.\n", encoding="utf-8")

    commands_dir = tmp_path / "commands"
    commands_dir.mkdir(parents=True, exist_ok=True)
    (commands_dir / "mind-release.json").write_text(json.dumps({"name": "mind-release", "description": "Release mind"}), encoding="utf-8")

    mem_dir = tmp_path / "memory"
    mem_dir.mkdir(parents=True, exist_ok=True)
    (mem_dir / "2026-11-13.md").write_text("- **09:15:** Released 1.28.81-mind\n", encoding="utf-8")
    (mem_dir / "MANIFEST.md").write_text("# MANIFEST\n## Active\n- id=U1 status=in_progress what=\"Uniform experience\" files=tower/\n", encoding="utf-8")

    (tmp_path / "corridors.json").write_text(
        json.dumps([
            {
                "name": "next-ui",
                "slug": "next_ui",
                "bearing": "Uniform experience across all harness organs.",
                "set_by": "mind",
                "opened_at": "2026-11-13T09:00:00+00:00",
                "closed_at": None,
            }
        ]),
        encoding="utf-8",
    )
    (tmp_path / "drone_state.json").write_text(
        json.dumps({"selected": "nebius:nvidia/Nemotron-3-Ultra-550b-a55b", "qualified": True}),
        encoding="utf-8",
    )


def _make_app(tmp_path: Path) -> Flask:
    from tower.next_ui import register_next_ui

    app = Flask(
        __name__,
        template_folder=str(TEMPLATE_DIR),
        static_folder=str(STATIC_DIR),
    )
    register_next_ui(app, agent=None, scheduler=None, data_root=tmp_path)
    return app


def test_live_workspace_exposes_your_mind_connections_and_settings_organs(tmp_path):
    _seed_full_harness(tmp_path)
    app = _make_app(tmp_path)
    client = app.test_client()

    live = client.get("/api/next-ui/live").get_json()
    assert "your_mind" in live
    assert "connections" in live
    assert "settings_help" in live

    # 1. your_mind has all 4 cards populated with real data; Dreams moved to Memory
    ym = live["your_mind"]
    assert len(ym["cards"]) == 4
    titles = [c["title"] for c in ym["cards"]]
    assert titles == [
        "Identity & voice",
        "Prompt manager",
        "Skills",
        "Lessons",
    ]
    by_title = {c["title"]: c for c in ym["cards"]}
    assert "Calm, sovereign" in by_title["Identity & voice"]["summary"]
    assert "11" in by_title["Prompt manager"]["summary"]
    assert by_title["Skills"]["count"] >= 2
    assert "drone-dispatch" in " ".join(by_title["Skills"]["items"])
    assert by_title["Lessons"]["count"] >= 2
    assert "S001" in " ".join(by_title["Lessons"]["items"])

    # 2. connections exposes brain, drone, channels/lease, and vault/surfaces
    conn = live["connections"]
    assert "Nemotron-3-Ultra-550b-a55b" in conn["drone"]["model"]
    assert "lease" in conn
    assert "surfaces" in conn
    routes = [s["href"] for s in conn["surfaces"]]
    for expected_route in ("/chat", "/keys", "/backup", "/media", "/delta", "/fold", "/manifest", "/drone/briefs"):
        assert expected_route in routes

    # 3. settings_help exposes skins, inspector state, manifest/fold summary, and readiness
    sh = live["settings_help"]
    skin_ids = [s["id"] for s in sh["skins"]]
    assert "obsidian-gold" in skin_ids
    assert "starlight-silver" in skin_ids
    assert "forest-moss" in skin_ids
    assert "inspector" in sh
    assert "manifest_count" in sh


def test_api_next_ui_hub_returns_complete_organ_directory(tmp_path):
    _seed_full_harness(tmp_path)
    app = _make_app(tmp_path)
    client = app.test_client()

    res = client.get("/api/next-ui/hub")
    assert res.status_code == 200
    hub = res.get_json()
    assert hub["ok"] is True
    assert "heading" in hub
    assert hub["heading"]["name"] == "next-ui"
    assert "your_mind" in hub
    assert "connections" in hub
    assert "settings_help" in hub
    assert len(hub["surfaces"]) >= 9
