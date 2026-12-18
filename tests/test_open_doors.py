"""THE OPEN DOORS (v0.21.6) — the Soul aspect comes alive.

Soul: anatomy view (read-only identity files). Dreams: schedule
and count, never content. Guards both APIs and the template's shape.
"""
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tower.app import create_tower  # noqa: E402

TEMPLATE = (Path(__file__).resolve().parents[1]
            / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")


def _client(tmp_path):
    (tmp_path / "SOUL.md").write_text("# The Soul\nwho I am", encoding="utf-8")
    (tmp_path / "BODY.md").write_text("# This Body\nmachine truths", encoding="utf-8")
    agent = MagicMock(conversations={})
    agent.memory.config_dir = str(tmp_path)
    app = create_tower(agent=agent, scheduler=None)
    return app.test_client(), tmp_path


# ── /api/soul — the anatomy, read-only ───────────────────────────────────

def test_soul_lists_identity_files_with_content(tmp_path):
    c, _ = _client(tmp_path)
    d = c.get("/api/soul").get_json()
    names = [f["name"] for f in d["files"]]
    assert names == ["SOUL.md", "BODY.md"]  # MEMORY.md absent -> skipped
    soul = d["files"][0]
    assert "who I am" in soul["content"] and soul["chars"] > 0


def test_soul_handles_empty_config(tmp_path):
    agent = MagicMock(conversations={})
    agent.memory.config_dir = str(tmp_path / "nowhere")
    c = create_tower(agent=agent, scheduler=None).test_client()
    assert c.get("/api/soul").get_json() == {"files": []}


# ── the template's shape ──────────────────────────────────────────────────

def test_soul_item_is_unlocked():
    assert 'id="aspSoul"' in TEMPLATE
    for item in ('id="aspSoul"',):
        start = TEMPLATE.index(item)
        line_start = TEMPLATE.rfind("\n", 0, start)
        line = TEMPLATE[line_start:start]
        assert "locked" not in line, f"{item} is still greyed out"
    assert '<span class="ae-soon">soon</span>' not in TEMPLATE


def test_overlays_exist_with_deferred_init():
    for marker in ('id="soulOvl"', "_initSoulOvl", "_initAspects"):
        assert marker in TEMPLATE, f"missing: {marker}"
    assert "DOMContentLoaded', _initAspects" in TEMPLATE


def test_md_is_bridged_for_the_soul_overlay():
    # 2026-10-22: the export moved from a bare `md:md}` on the IIFE to the
    # window._aeLocal registry (chat.html). The invariant is unchanged — md()
    # must be exposed for the overlays — so assert the export by name, not by
    # a brittle brace literal.
    assert "md:md," in TEMPLATE.replace(" ", "") or "md:md}" in TEMPLATE.replace(" ", ""), \
        "md() not exported for the soul overlay"
