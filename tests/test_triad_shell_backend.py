"""Unit tests for Triad Shell backend state in harness/workspace_live.py."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_build_live_workspace_state_includes_triad_pillars_prompt_studio_and_skills(tmp_path: Path):
    from harness.workspace_live import build_live_workspace_state

    cfg = tmp_path / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "SOUL.md").write_text("# SOUL.md\nCalm, sovereign, and direct.\n", encoding="utf-8")
    (cfg / "SCARS.md").write_text("- [S001 | 2026-09-20 | corridor: aedelgard] Verify shape at destination.\n", encoding="utf-8")

    skills_dir = tmp_path / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)
    (skills_dir / "drone-dispatch.md").write_text(
        "# Skill: drone-dispatch (v2.2)\nDispatch coding work to the sandboxed worker drone.\n",
        encoding="utf-8",
    )
    (skills_dir / "mind-release.md").write_text(
        "# Skill: mind-release (v1.3.1)\nRoute A mind release verification and publication.\n",
        encoding="utf-8",
    )

    state = build_live_workspace_state(tmp_path)
    assert "triad" in state, "build_live_workspace_state must include 'triad'"
    triad = state["triad"]

    # 1. Three top pillars: Mind, Memory, Knowledge
    pillars = triad.get("pillars")
    assert isinstance(pillars, list) and len(pillars) == 3
    assert [p["id"] for p in pillars] == ["mind", "memory", "knowledge"]
    assert [p["label"] for p in pillars] == ["Mind", "Memory", "Knowledge"]
    assert [p["default_door"] for p in pillars] == ["workspace", "palace", "skills"]

    mind_doors = [d["id"] for d in pillars[0]["doors"]]
    memory_doors = [d["id"] for d in pillars[1]["doors"]]
    knowledge_doors = [d["id"] for d in pillars[2]["doors"]]
    assert mind_doors == ["workspace", "mission", "your_mind", "prompt_studio", "connections"]
    assert memory_doors == ["palace", "memory", "backup"]
    assert knowledge_doors == ["skills", "scars", "media", "evidence"]

    # 2. Triad-grouped Prompt Studio buckets (Mind, Memory, Knowledge) with SOUL.md sacrifice warning
    ps = triad.get("prompt_studio")
    assert isinstance(ps, dict)
    buckets = ps.get("buckets")
    assert isinstance(buckets, list) and [b["id"] for b in buckets] == ["mind", "memory", "knowledge"]

    mind_layers = {layer["id"]: layer for layer in buckets[0]["layers"]}
    assert "constitution" in mind_layers and mind_layers["constitution"]["required"] is True
    assert "soul_md" in mind_layers and mind_layers["soul_md"]["required"] is False
    warning = mind_layers["soul_md"].get("sacrifice_warning", "")
    assert "SOUL.md" in warning and ("identity" in warning.lower() or "soul" in warning.lower())

    memory_layers = {layer["id"]: layer for layer in buckets[1]["layers"]}
    assert "palace_wakeup" in memory_layers
    assert "daily_logs" in memory_layers

    knowledge_layers = {layer["id"]: layer for layer in buckets[2]["layers"]}
    assert "skills_index" in knowledge_layers
    assert "scars_md" in knowledge_layers

    # 3. Live skills list for Knowledge -> Skills door
    skills = triad.get("skills")
    assert isinstance(skills, list) and len(skills) == 2
    skill_ids = [s["id"] for s in skills]
    assert "drone-dispatch" in skill_ids and "mind-release" in skill_ids
