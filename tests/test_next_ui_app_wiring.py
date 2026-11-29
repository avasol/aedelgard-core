"""Acceptance tests for Job 6: tower/app.py wiring of register_next_ui."""
from __future__ import annotations

from pathlib import Path

from harness.code_health import FILE_LINE_CEILINGS

ROOT = Path(__file__).resolve().parents[1]
APP_PY = ROOT / "tower" / "app.py"


def test_tower_app_registers_next_ui_within_code_health_ceiling():
    src = APP_PY.read_text(encoding="utf-8")
    lines = src.splitlines()
    ceiling = FILE_LINE_CEILINGS.get("tower/app.py", 5653)
    assert len(lines) <= ceiling, f"tower/app.py exceeded {ceiling} line ceiling: {len(lines)}"
    assert "from tower.next_ui import register_next_ui" in src
    assert "register_next_ui(" in src
