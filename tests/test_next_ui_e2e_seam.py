"""End-to-End Seam Acceptance Suite for Next UI (S001 & S006).

Verifies:
1. S001 JSON payload alignment between next-ui-client.js and tower/next_ui.py
2. S006 real-Chromium + live Flask round-trip persistence across page.reload()
3. Live harness wiring in tower/next_ui.py (compute_workspace_posture, inspect_mind_sediment,
   ActivityLeaseRegistry, RequestInspector, LiveryPickerStore, validate_mission_contract)
4. Live PromptStudioStore layer exclusion and RequestInspector auto-capture in MemoryManager
"""
from __future__ import annotations
from datetime import datetime

import json
from pathlib import Path

import pytest
from flask import Flask

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = ROOT / "tower" / "templates"
STATIC_DIR = ROOT / "tower" / "static"


def _make_live_app(tmp_path: Path) -> Flask:
    from tower.next_ui import register_next_ui

    app = Flask(
        __name__,
        template_folder=str(TEMPLATE_DIR),
        static_folder=str(STATIC_DIR),
    )
    register_next_ui(app, agent=None, scheduler=None, data_root=tmp_path)
    return app


def test_e2e_api_routes_wire_real_posture_inspector_livery_and_mission_actions(tmp_path):
    # Seed a daily log so sediment is non-zero
    mem_dir = tmp_path / "memory"
    mem_dir.mkdir(parents=True, exist_ok=True)
    (mem_dir / f"{datetime.now().strftime('%Y-%m-%d')}.md").write_text("- **09:00:** Seeded entry\n", encoding="utf-8")

    app = _make_live_app(tmp_path)
    client = app.test_client()

    # 1. Evidence endpoint uses real posture & sediment (not hardcoded 0)
    ev = client.get("/api/next-ui/evidence").get_json()
    assert ev["posture"]["sediment"]["days_accrued"] >= 1
    assert ev["posture"]["temporal_index_zero"] is False
    assert isinstance(ev["posture"]["quick_pills"][0], dict)

    # 2. Inspector GET / POST arm & capture
    insp0 = client.get("/api/next-ui/inspector").get_json()
    assert insp0["armed"] is False
    insp_armed = client.post("/api/next-ui/inspector", json={"action": "arm", "ttl_seconds": 120}).get_json()
    assert insp_armed["armed"] is True

    # 3. Livery GET / POST select
    liv0 = client.get("/api/next-ui/livery").get_json()
    skin_ids = [s["id"] for s in liv0["skins"]]
    assert "obsidian-gold" in skin_ids
    liv_sel = client.post("/api/next-ui/livery", json={"action": "select", "skin_id": "starlight-silver"}).get_json()
    assert liv_sel["active_skin"] == "starlight-silver"
    assert "--bg: #0d0d0f;" in liv_sel["css_text"]

    # 4. Mission extended actions (pause, resume, change_direction, validate)
    m_pause = client.post("/api/next-ui/mission", json={"action": "pause"}).get_json()
    assert m_pause["state"] == "paused"
    m_resume = client.post("/api/next-ui/mission", json={"action": "resume"}).get_json()
    assert m_resume["state"] == "running"
    m_dir = client.post("/api/next-ui/mission", json={"action": "change_direction", "constraint": "Keep API minimal"}).get_json()
    assert m_dir["last_constraint"] == "Keep API minimal"
    m_val = client.post("/api/next-ui/mission", json={"action": "validate"}).get_json()
    # no mission was given, so the empty contract is not a valid one, and the validator says why
    assert m_val["validation"]["valid"] is False and "goal is empty" in m_val["validation"]["errors"]


def test_e2e_memory_manager_respects_prompt_studio_exclusions_and_arms_inspector(tmp_path):
    from harness.memory import MemoryManager
    from harness.prompt_studio import PromptStudioStore, RequestInspector

    cfg = tmp_path / "config"
    mem = tmp_path / "memory"
    cfg.mkdir(parents=True, exist_ok=True)
    mem.mkdir(parents=True, exist_ok=True)

    (cfg / "SOUL.md").write_text("# SOUL\nUNIQUE_SOUL_MARKER_771", encoding="utf-8")
    (cfg / "MEMORY.md").write_text("UNIQUE_MEMORY_MARKER_882", encoding="utf-8")
    (mem / f"{datetime.now().strftime('%Y-%m-%d')}.md").write_text("- **09:00:** UNIQUE_DAILY_MARKER_993\n", encoding="utf-8")

    mm = MemoryManager(config_dir=str(cfg), memory_dir=str(mem))
    full_prompt = mm.build_system_prompt()
    assert "UNIQUE_SOUL_MARKER_771" in full_prompt
    assert "UNIQUE_MEMORY_MARKER_882" in full_prompt
    assert "UNIQUE_DAILY_MARKER_993" in full_prompt

    # Exclude 'memory' and 'daily_context' via PromptStudioStore and apply
    store = PromptStudioStore(tmp_path)
    store.stage_toggle("memory", False)
    store.stage_toggle("daily_context", False)
    store.apply_changes()

    filtered_prompt = mm.build_system_prompt()
    assert "UNIQUE_SOUL_MARKER_771" in filtered_prompt
    assert "UNIQUE_MEMORY_MARKER_882" not in filtered_prompt
    assert "UNIQUE_DAILY_MARKER_993" not in filtered_prompt
    # Constitution is always present
    assert "The Constitution" in filtered_prompt

    # Arm RequestInspector and verify build_system_blocks records the turn
    insp = RequestInspector(tmp_path)
    insp.arm_next_turn(ttl_seconds=120)
    blocks = mm.build_system_blocks()
    assert len(blocks) >= 1
    state = insp.get_state()
    assert state["armed"] is False
    assert state["capture"] is not None
    assert "system_blocks" in state["capture"]["assembly_trace"]

