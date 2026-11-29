"""Wave 4 F7 + D6 acceptance tests: reflex_arc persists stale note to ledger and records skill use."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from harness import reflex_arc, skill_usage


def test_reflex_arc_persists_two_consecutive_fails_stale_note_on_disk(tmp_path: Path):
    commands_dir = tmp_path / "commands"
    ledger_dir = tmp_path / "memory"
    commands_dir.mkdir(parents=True)
    ledger_dir.mkdir(parents=True)

    recipe = {
        "name": "flaky-check",
        "description": "Test recipe",
        "steps": ["echo fail"],
    }
    (commands_dir / "flaky-check.json").write_text(json.dumps(recipe), encoding="utf-8")

    async def always_fail(_step: str) -> str:
        return "[exit 1] boom"

    asyncio.run(reflex_arc.run_recipe("flaky-check", commands_dir, ledger_dir, run_step=always_fail))
    asyncio.run(reflex_arc.run_recipe("flaky-check", commands_dir, ledger_dir, run_step=always_fail))

    entries = reflex_arc._read_ledger(ledger_dir)
    assert len(entries) == 2
    assert "marked stale" in str(entries[-1].get("note") or "").lower()

    digest = reflex_arc.goodnight_digest(ledger_dir)
    assert "marked stale" in digest.lower()


def test_reflex_arc_records_skill_use_when_recipe_links_to_skill(tmp_path: Path):
    commands_dir = tmp_path / "commands"
    skills_dir = tmp_path / "skills"
    ledger_dir = tmp_path / "memory"
    commands_dir.mkdir(parents=True)
    skills_dir.mkdir(parents=True)
    ledger_dir.mkdir(parents=True)

    (skills_dir / "deploy-check.md").write_text("# Skill: deploy-check\n", encoding="utf-8")
    recipe = {
        "name": "deploy-check",
        "description": "Linked recipe",
        "skill": "deploy-check",
        "steps": ["echo ok"],
    }
    (commands_dir / "deploy-check.json").write_text(json.dumps(recipe), encoding="utf-8")

    async def always_ok(_step: str) -> str:
        return "ok"

    asyncio.run(reflex_arc.run_recipe("deploy-check", commands_dir, ledger_dir, run_step=always_ok))

    usage = skill_usage.load_usage(skills_dir)
    assert usage.get("deploy-check", {}).get("use_count", 0) >= 1
