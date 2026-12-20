"""Unit tests for Triad Shell backend state in harness/workspace_live.py."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_build_live_workspace_state_includes_triad_prompt_studio_buckets(tmp_path: Path):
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

    # 1. The sidebar's doors live in chat.html alone; the backend no longer keeps a second list
    assert "pillars" not in triad

    # 2. Triad-grouped Prompt Studio buckets (Mind, Memory, Knowledge) with SOUL.md sacrifice warning
    ps = triad.get("prompt_studio")
    assert isinstance(ps, dict)
    buckets = ps.get("buckets")
    assert isinstance(buckets, list) and [b["id"] for b in buckets] == ["mind", "memory", "knowledge"]

    mind_layers = {layer["id"]: layer for layer in buckets[0]["layers"]}
    assert "constitution" in mind_layers and mind_layers["constitution"]["required"] is True
    assert "soul_md" in mind_layers and mind_layers["soul_md"]["required"] is False
    warning = mind_layers["soul_md"].get("sacrifice_warning", "")
    assert "SOUL.md" in warning and "persona" in warning.lower()
    assert mind_layers["soul_md"]["title"] == "Persona"

    memory_layers = {layer["id"]: layer for layer in buckets[1]["layers"]}
    assert "palace_wakeup" in memory_layers
    assert "daily_logs" in memory_layers

    knowledge_layers = {layer["id"]: layer for layer in buckets[2]["layers"]}
    assert "skills_index" in knowledge_layers
    assert "scars_md" in knowledge_layers

    # 3. The Skills door reads /api/lodge (signal-skills.js), not a list built here
    assert "skills" not in triad
