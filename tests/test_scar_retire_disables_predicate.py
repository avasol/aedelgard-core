"""Acceptance tests for harness/scars.py: retiring a scar disables its
matching rows in sibling scar_predicates.json without touching other scars."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness import scars


@pytest.fixture
def scar_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cfg = tmp_path / "config"
    mem = tmp_path / "memory"
    skills = tmp_path / "skills"
    cfg.mkdir()
    mem.mkdir()
    skills.mkdir()
    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(mem))
    monkeypatch.setenv("AEDELGARD_SKILLS_DIR", str(skills))
    monkeypatch.delenv("AEDELGARD_SCARS_FILE", raising=False)
    monkeypatch.setattr(scars, "_current_corridor", lambda: "main")
    return tmp_path


def test_retire_disables_matching_predicates_and_preserves_others(scar_env: Path):
    scars.promote("Before committing -> verify commit ids.")
    scars.promote("Before publishing -> verify clean tree.")

    pred_path = scar_env / "config" / "scar_predicates.json"
    pred_path.write_text(
        json.dumps(
            {
                "predicates": [
                    {
                        "scar_id": "S001",
                        "name": "commit ids",
                        "command_regex": r"\bgit\s+commit\b",
                        "check_cmd": ["{python}", "-c", "import sys; sys.exit(1)"],
                        "enabled": True,
                    },
                    {
                        "scar_id": "S002",
                        "name": "clean tree",
                        "command_regex": r"\bgit\s+push\b",
                        "check_cmd": ["{python}", "-c", "import sys; sys.exit(0)"],
                        "enabled": True,
                    },
                ]
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    out = scars.retire("S001", "graduated to code")
    assert out.startswith("Retired S001")

    saved = json.loads(pred_path.read_text(encoding="utf-8"))
    by_id = {row["scar_id"]: row for row in saved["predicates"]}
    assert by_id["S001"]["enabled"] is False
    assert by_id["S002"]["enabled"] is True


def test_retire_tolerates_missing_or_corrupt_predicates_file(scar_env: Path):
    scars.promote("Before deploying -> verify config.")
    pred_path = scar_env / "config" / "scar_predicates.json"
    pred_path.write_text("{not valid json", encoding="utf-8")

    out = scars.retire("S001", "no longer needed")
    assert out.startswith("Retired S001")
    assert scars.list_scars() == []
