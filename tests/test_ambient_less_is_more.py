"""Acceptance tests for the 'Less Is More' ambient reflection curation block in harness/ambient.py.

Every ambient reflection tick calls ``AmbientState.render_for_prompt(history_depth=4)``.
Alongside the dream-thread continuity, ``AmbientState`` must now provide a
deterministic, zero-LLM-cost ``render_less_is_more()`` pass (included in
``render_for_prompt()``) that:
  1. Runs ``skill_usage.curate_inactive_skills(skills_dir)`` when ``skills/`` exists,
     reads ``skills/_bench.json`` and ``skills/*.md``, and surfaces active vs. benched
     counts plus unbenched dormant/zero-use skill candidates.
  2. Runs ``notarize.regraph_vault(data_root)`` when ``notarized/`` exists so older
     Obsidian markdown documents stay re-graphed with forward wikilinks, backlinks,
     and supersession status on every ambient tick.
  3. Emits the compact ``LESS IS MORE`` prompt guidance naming the proper Prompt Studio
     and Lodge mechanics (``/api/lodge/bench``, ``/api/prompt/anatomy``, ``> **SUPERSEDED``),
     ``obsidian-notarize`` / ``regraph_vault``, and corridor / ``DELETE_LEDGER.md`` hygiene.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from harness.ambient import AmbientState
from harness.notarize import notarize_document
from harness.skill_usage import load_usage


def test_render_less_is_more_curates_skills_and_surfaces_lodge_mechanics(tmp_path: Path):
    data_root = tmp_path / "data"
    cfg_dir = data_root / "config"
    skills_dir = data_root / "skills"
    cfg_dir.mkdir(parents=True)
    skills_dir.mkdir(parents=True)

    # 1 active used skill, 1 active zero-use dormant candidate, 1 benched skill, 1 superseded skill
    (skills_dir / "active-used.md").write_text(
        "# Skill: active-used — v1.0\n## When to use\nUsed regularly.\n",
        encoding="utf-8",
    )
    (skills_dir / "old-era-dormant.md").write_text(
        "# Skill: old-era-dormant — v1.0\n## When to use\nLegacy procedure.\n",
        encoding="utf-8",
    )
    (skills_dir / "already-benched.md").write_text(
        "# Skill: already-benched — v1.0\n## When to use\nBenched skill.\n",
        encoding="utf-8",
    )
    (skills_dir / "retired-playbook.md").write_text(
        "> **SUPERSEDED 2026-11-18 by active-used.**\n# Skill: retired-playbook — v1.0\n",
        encoding="utf-8",
    )
    (skills_dir / "_bench.json").write_text(
        json.dumps({"benched": ["already-benched"]}),
        encoding="utf-8",
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    old_iso = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
    (skills_dir / ".usage.json").write_text(
        json.dumps(
            {
                "active-used": {
                    "view_count": 5,
                    "use_count": 3,
                    "patch_count": 0,
                    "created_at": now_iso,
                    "last_activity_at": now_iso,
                    "state": "active",
                    "pinned": False,
                },
                "old-era-dormant": {
                    "view_count": 0,
                    "use_count": 0,
                    "patch_count": 0,
                    "created_at": old_iso,
                    "last_activity_at": old_iso,
                    "state": "active",
                    "pinned": False,
                },
            }
        ),
        encoding="utf-8",
    )

    amb = AmbientState(str(cfg_dir))
    block = amb.render_less_is_more()

    assert "LESS IS MORE" in block
    assert "/api/lodge/bench" in block
    assert "/api/prompt/anatomy" in block
    assert "SUPERSEDED" in block
    assert "DELETE_LEDGER.md" in block
    # 2 active in-prompt skills (active-used and old-era-dormant), 1 benched
    assert "2 active" in block
    assert "1 benched" in block
    assert "old-era-dormant" in block

    # Verify curate_inactive_skills ran on skills_dir (20d inactive non-exempt -> stale)
    usage = load_usage(skills_dir)
    assert usage["old-era-dormant"]["state"] == "stale"


def test_render_less_is_more_regraphs_notarized_vault_and_renders_in_prompt(tmp_path: Path):
    data_root = tmp_path / "data"
    cfg_dir = data_root / "config"
    cfg_dir.mkdir(parents=True)

    # Seed two notarized documents where the older one mentions the newer one's title in plain text
    notarize_document(
        data_root,
        title="Early Architecture Note",
        heading="aedelgard",
        kind="note",
        body="This early note discusses Constellation Vault Protocol before it was notarized.",
    )
    notarize_document(
        data_root,
        title="Constellation Vault Protocol",
        heading="aedelgard",
        kind="spec",
        body="Defines the canonical body seal and re-graph pass.",
    )

    amb = AmbientState(str(cfg_dir))
    amb.seed_thread("Pruning stale skills and re-graphing vault")
    rendered = amb.render_for_prompt(history_depth=4)

    assert "YOUR CURRENT THREAD OF ATTENTION" in rendered
    assert "LESS IS MORE" in rendered
    assert "2 doc(s)" in rendered or "2 notarized" in rendered
    assert (data_root / "notarized" / "_graph.json").is_file()
    graph = json.loads((data_root / "notarized" / "_graph.json").read_text(encoding="utf-8"))
    assert len(graph["nodes"]) == 2
    assert len(graph["edges"]) >= 1
