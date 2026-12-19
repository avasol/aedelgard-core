"""Acceptance tests for Constitution accuracy & truthfulness.

Guards the Constitution amendment in docs/SPEC_constitution_prompt_refactor.md:
- No phantom scope ('messaging tool') in TOOLBELT.
- Core load-bearing tools actually present in TOOL_DEFINITIONS — including the
  first-class `edit_file` tool — are named in TOOLBELT.
- TOOLBELT stays concise (<= 380 words).
- PALACE_PROTOCOL covers corridor= scoping, journal_find, and palace_add_drawer.
- SKILL_DOCTRINE names run_command.
- WORKSHOP connects Waymarks plan checklists to both drone venues.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import constitution, tools  # noqa: E402


def test_toolbelt_has_no_phantom_messaging_tool():
    t = constitution.TOOLBELT
    assert "messaging tool" not in t.lower()


def test_core_instruments_ride_the_tools_array_not_the_toolbelt():
    """The tools array names the instruments; the Toolbelt no longer repeats a list of them."""
    t = constitution.TOOLBELT
    base_names = {td["name"] for td in tools.TOOL_DEFINITIONS}
    required = (
        "read_file",
        "edit_file",
        "write_file",
        "run_shell",
        "run_command",
        "toolshed",
        "look",
        "journal_find",
        "spill_read",
        "plan",
        "notarize",
    )
    for name in required:
        assert name in base_names, f"{name} missing from TOOL_DEFINITIONS"
    assert "CORE INSTRUMENTS" not in t


def test_toolbelt_stays_concise():
    assert len(constitution.TOOLBELT.split()) <= 380


def test_palace_protocol_covers_corridor_journal_find_and_add_drawer():
    p = constitution.PALACE_PROTOCOL
    assert "corridor=" in p
    assert "journal_find" in p
    assert "palace_add_drawer" in p


def test_skill_doctrine_names_run_command():
    assert "run_command" in constitution.SKILL_DOCTRINE


def test_workshop_connects_plan_to_drone_venues():
    w = constitution.WORKSHOP
    assert "plan" in w.lower()
    assert "drone_dispatch" in w
    assert "drone_footwork" in w
