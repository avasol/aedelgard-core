"""Acceptance tests for retired-scar gating in harness/scar_predicates.py."""

from __future__ import annotations

import json
from pathlib import Path

from harness import scar_predicates, scars


def _write_predicates(data_root: Path, predicates: list[dict]) -> Path:
    cfg = data_root / "config" / "scar_predicates.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"predicates": predicates}, indent=2), encoding="utf-8")
    return cfg


def _write_scars(data_root: Path, lines: list[str], *, last_id: int | None = None) -> Path:
    path = data_root / "config" / "SCARS.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(lines)
    if body:
        body += "\n"
    tail = f"<!-- scars:last S{last_id:03d} -->\n" if last_id is not None else ""
    path.write_text(
        f"# Scars\n\n{scars.BEGIN}\n{body}{scars.END}\n{tail}",
        encoding="utf-8",
    )
    return path


def test_retired_scar_predicate_is_skipped_when_scars_md_exists(tmp_path):
    """If config/SCARS.md exists and does not list S007 as active, an enabled
    S007 row in scar_predicates.json must not fire."""
    _write_scars(
        tmp_path,
        ["- [S003 | promoted 2026-10-19 | corridor: main] Check live sources."],
        last_id=7,
    )
    _write_predicates(
        tmp_path,
        [
            {
                "scar_id": "S007",
                "name": "retired scar check",
                "command_regex": r"\bgit\s+commit\b",
                "check_cmd": ["{python}", "-c", "import sys; sys.exit(1)"],
                "enabled": True,
            }
        ],
    )

    res = scar_predicates.evaluate(
        'git commit -m "probe"', data_root=tmp_path, working_dir=tmp_path
    )
    assert res is None


def test_active_scar_predicate_still_fires_when_scars_md_exists(tmp_path):
    """An active scar listed in config/SCARS.md continues to fire normally."""
    _write_scars(
        tmp_path,
        [
            "- [S003 | promoted 2026-10-19 | corridor: main] Check live sources.",
            "- [S007 | promoted 2026-11-10 | corridor: main] Commit ids are real.",
        ],
        last_id=7,
    )
    _write_predicates(
        tmp_path,
        [
            {
                "scar_id": "S007",
                "name": "active scar check",
                "command_regex": r"\bgit\s+commit\b",
                "check_cmd": ["{python}", "-c", "import sys; sys.exit(1)"],
                "enabled": True,
            }
        ],
    )

    res = scar_predicates.evaluate(
        'git commit -m "probe"', data_root=tmp_path, working_dir=tmp_path
    )
    assert res is not None and res.passed is False
    assert res.scar_id == "S007"


def test_empty_scars_md_skips_retired_scar_predicates(tmp_path):
    """When all scars have been retired (empty BEGIN..END block), predicates
    for those scars must not fire."""
    _write_scars(tmp_path, [], last_id=7)
    _write_predicates(
        tmp_path,
        [
            {
                "scar_id": "S007",
                "name": "all retired",
                "command_regex": r"\bgit\s+commit\b",
                "check_cmd": ["{python}", "-c", "import sys; sys.exit(1)"],
                "enabled": True,
            }
        ],
    )

    res = scar_predicates.evaluate(
        'git commit -m "probe"', data_root=tmp_path, working_dir=tmp_path
    )
    assert res is None
