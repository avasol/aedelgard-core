"""THE OPEN DOORS (v0.21.6) — the Soul and Dreams aspects come alive.

Soul: anatomy view (read-only identity files) + THE SCHOOLS switchboard
(/api/soul/principles GET/POST over the v0.21.5 manifest). Dreams: schedule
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
    pdir = tmp_path / "principles"
    pdir.mkdir()
    (pdir / "coding-karpathy.md").write_text("# Pragmatic Caution\n...", encoding="utf-8")
    (pdir / "coding-tdd.md").write_text("# Test-First (TDD)\n...", encoding="utf-8")
    (tmp_path / "principles.json").write_text(
        json.dumps({"enabled": ["coding-karpathy"]}), encoding="utf-8")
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


# ── /api/soul/principles — THE SCHOOLS switchboard ───────────────────────

def test_principles_get_lists_modules_with_state(tmp_path):
    c, _ = _client(tmp_path)
    mods = c.get("/api/soul/principles").get_json()["modules"]
    by = {m["name"]: m for m in mods}
    assert by["coding-karpathy"]["enabled"] is True
    assert by["coding-tdd"]["enabled"] is False
    assert by["coding-karpathy"]["title"] == "Pragmatic Caution"


def test_principles_post_toggles_manifest(tmp_path):
    c, cfg = _client(tmp_path)
    d = c.post("/api/soul/principles",
               json={"name": "coding-tdd", "enabled": True}).get_json()
    by = {m["name"]: m["enabled"] for m in d["modules"]}
    assert by == {"coding-karpathy": True, "coding-tdd": True}
    manifest = json.loads((cfg / "principles.json").read_text())
    assert manifest["enabled"] == ["coding-karpathy", "coding-tdd"]
    # and off again
    c.post("/api/soul/principles", json={"name": "coding-karpathy", "enabled": False})
    manifest = json.loads((cfg / "principles.json").read_text())
    assert manifest["enabled"] == ["coding-tdd"]


def test_principles_post_unknown_module_404(tmp_path):
    c, _ = _client(tmp_path)
    r = c.post("/api/soul/principles", json={"name": "no-such", "enabled": True})
    assert r.status_code == 404


def test_principles_manifest_comment_survives_toggle(tmp_path):
    """The manifest's explanatory '_' key must not be destroyed by a POST."""
    c, cfg = _client(tmp_path)
    (cfg / "principles.json").write_text(
        json.dumps({"_": "keep me", "enabled": ["coding-karpathy"]}), encoding="utf-8")
    c.post("/api/soul/principles", json={"name": "coding-tdd", "enabled": True})
    manifest = json.loads((cfg / "principles.json").read_text())
    assert manifest["_"] == "keep me"


# ── /api/dreams — schedule and count, never content ──────────────────────

def test_dreams_carries_schedule_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_STEWARD_DREAMER", "1")
    c, cfg = _client(tmp_path)
    (cfg / "ambient_state.json").write_text(json.dumps(
        {"history": [1, 2], "current_thread": {"t": "x"}}), encoding="utf-8")
    d = c.get("/api/dreams").get_json()
    assert d["count"] == 3 and d["thread_open"] is True
    assert "enabled" in d and "next_at" in d
    if d["enabled"]:
        assert d["next_at"] is None or "T" in d["next_at"]


def test_dreams_never_leaks_content(tmp_path):
    c, cfg = _client(tmp_path)
    (cfg / "ambient_state.json").write_text(json.dumps(
        {"history": [{"topic": "SECRET-THREAD"}], "current_thread": None}),
        encoding="utf-8")
    body = c.get("/api/dreams").get_data(as_text=True)
    assert "SECRET-THREAD" not in body


# ── the template's shape ──────────────────────────────────────────────────

def test_soul_and_dreams_items_are_unlocked():
    assert 'id="aspSoul"' in TEMPLATE and 'id="aspDreams"' in TEMPLATE
    for item in ('id="aspSoul"', 'id="aspDreams"'):
        start = TEMPLATE.index(item)
        line_start = TEMPLATE.rfind("\n", 0, start)
        line = TEMPLATE[line_start:start]
        assert "locked" not in line, f"{item} is still greyed out"
    assert '<span class="ae-soon">soon</span>' not in TEMPLATE


def test_overlays_exist_with_deferred_init():
    for marker in ('id="soulOvl"', 'id="dreamOvl"', "_initSoulOvl",
                   "_initDreamOvl", "_initAspects"):
        assert marker in TEMPLATE, f"missing: {marker}"
    assert "DOMContentLoaded', _initAspects" in TEMPLATE


def test_md_is_bridged_for_the_soul_overlay():
    # 2026-10-22: the export moved from a bare `md:md}` on the IIFE to the
    # window._aeLocal registry (chat.html). The invariant is unchanged — md()
    # must be exposed for the overlays — so assert the export by name, not by
    # a brittle brace literal.
    assert "md:md," in TEMPLATE.replace(" ", "") or "md:md}" in TEMPLATE.replace(" ", ""), \
        "md() not exported for the soul overlay"


def test_dreams_overlay_shows_no_content_by_design():
    seg = TEMPLATE[TEMPLATE.index('id="dreamOvl"'):]
    seg = seg[:seg.index("</html>")]
    assert "never act" in seg and "shared in conversation" in seg
