"""Wave 4 D6 acceptance tests: viewed skills are not falsely flagged dormant in ambient summary."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from harness.ambient import AmbientState


def test_viewed_skill_with_zero_use_count_is_not_flagged_dormant(tmp_path: Path):
    data_root = tmp_path / "data"
    cfg_dir = data_root / "config"
    skills_dir = data_root / "skills"
    cfg_dir.mkdir(parents=True)
    skills_dir.mkdir(parents=True)

    (skills_dir / "viewed-only.md").write_text(
        "# Skill: viewed-only — v1.0\n## When to use\nRead during turns.\n",
        encoding="utf-8",
    )
    (skills_dir / "never-touched.md").write_text(
        "# Skill: never-touched — v1.0\n## When to use\nUnused.\n",
        encoding="utf-8",
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    (skills_dir / ".usage.json").write_text(
        json.dumps(
            {
                "viewed-only": {
                    "view_count": 4,
                    "use_count": 0,
                    "patch_count": 0,
                    "created_at": now_iso,
                    "last_activity_at": now_iso,
                    "state": "active",
                    "pinned": False,
                },
                "never-touched": {
                    "view_count": 0,
                    "use_count": 0,
                    "patch_count": 0,
                    "created_at": now_iso,
                    "last_activity_at": now_iso,
                    "state": "active",
                    "pinned": False,
                },
            }
        ),
        encoding="utf-8",
    )

    amb = AmbientState(str(cfg_dir))
    block = amb.render_less_is_more()
    assert "never-touched" in block
    assert "viewed-only" not in block
