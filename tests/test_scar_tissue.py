"""THE SCAR TISSUE & THE GRAFT (v0.21.15).

Design (2026-07-19): repeated mistakes should promote themselves into
standing gates that ride the prompt ("scars"), filed under the compass
heading they were earned on and visualized accordingly (THE CHART); and
scars should lead autonomously to skills — a command that asks a naked
prompt to "set up the best possible skill for <this>" (THE GRAFT).

Covers: the scars module (promote/retire/list, corridor stamping, cap,
seed-on-first-promote), the stable-block article (clean tissue = newborn
byte-identical), the constitution article, DRAFT_ exclusion from the prompt
index, the graft (test seam, no network), and the Tower /api/compass chart.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import constitution, graft, scars  # noqa: E402
from harness.memory import MemoryManager  # noqa: E402
from tower.app import create_tower  # noqa: E402

TPL = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("AEDELGARD_SKILLS_DIR", str(tmp_path / "skills"))
    monkeypatch.delenv("AEDELGARD_SCARS_FILE", raising=False)
    # no open corridor unless a test sets one
    monkeypatch.setattr(scars, "_current_corridor", lambda: "")
    # never touch a real palace from these tests
    monkeypatch.setattr(graft, "_gather_evidence", lambda text: [])
    return tmp_path


# ── The scars module ───────────────────────────────────────────────────────

def test_clean_tissue(env):
    assert scars.list_scars() == []
    assert "tissue is clean" in scars.render_list()
    assert scars.stable_block_text() is None


def test_promote_seeds_file_and_stamps_id(env):
    out = scars.promote("Before deploying → verify by substance. (3 incidents)")
    assert out.startswith("Promoted S001")
    assert scars._scars_path().exists()
    got = scars.list_scars()
    assert got[0]["id"] == "S001" and got[0]["corridor"] == ""
    assert "harness.graft S001" in out  # the graft rung is offered in-breath


def test_promote_stamps_open_corridor(env, monkeypatch):
    monkeypatch.setattr(scars, "_current_corridor", lambda: "aedelgard")
    scars.promote("Before X → check Y.")
    s = scars.list_scars()[0]
    assert s["corridor"] == "aedelgard"
    assert "| corridor: aedelgard]" in scars._read()
    assert "🧭 aedelgard" in scars.render_list()


def test_cap_refuses_thirteenth(env):
    for i in range(scars.MAX_SCARS):
        assert scars.promote(f"gate {i}").startswith("Promoted")
    out = scars.promote("one too many")
    assert out.startswith("REFUSED") and "equilibrium" in out


def test_retire_removes_and_returns_text(env):
    scars.promote("Before X → check Y.")
    out = scars.retire("S001", "graduated to code")
    assert out.startswith("Retired S001") and "check Y" in out
    assert scars.list_scars() == []


def test_retire_unknown_fails_cleanly(env):
    assert scars.retire("S099").startswith("FAILED")


def test_mutations_are_audible(env):
    scars.promote("Before X → check Y.")
    logs = list((env / "memory").glob("*.md"))
    assert logs and "SCAR PROMOTED [S001]" in logs[0].read_text(encoding="utf-8")


# ── The stable block: clean tissue = newborn byte-identical ────────────────

def _mm(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    (cfg / "SOUL.md").write_text("# Soul\n\nI am.", encoding="utf-8")
    return MemoryManager(config_dir=str(cfg), memory_dir=str(tmp_path / "memory"))


def test_stable_block_untouched_without_scars(env):
    mm = _mm(env)
    text = mm.build_stable_text()
    assert "Scar Tissue" not in text  # newborn prompt byte-identical


def test_scars_ride_above_soul_beneath_constitution(env):
    scars.promote("Before X → check Y.")
    mm = _mm(env)
    text = mm.build_stable_text()
    i_palace = text.index("The Palace Protocol")
    i_scars = text.index("# Scar Tissue — gates earned by compound failure")
    i_soul = text.index("# Soul")
    assert i_palace < i_scars < i_soul
    assert "check Y" in text and constitution.SCAR_DOCTRINE in text


def test_scar_doctrine_is_a_constitution_article(env):
    ids = [a["id"] for a in constitution.ARTICLES]
    assert "scar_doctrine" in ids
    assert "scar_doctrine" in constitution.ARTICLE_IDS  # not benchable


# ── DRAFT_ skills: visible in the Lodge, never in the prompt ───────────────

def test_draft_skill_excluded_from_index_but_inventoried(env):
    mm = _mm(env)
    (mm.skills_dir / "DRAFT_route.md").write_text(
        "# Skill: route — v0.1 (GRAFT DRAFT)\n\n## When to use\nAlways.",
        encoding="utf-8")
    assert mm._load_skill_index() is None  # not in the prompt
    inv = {s["slug"]: s for s in mm.skill_inventory()}
    assert inv["DRAFT_route"]["status"] == "graft draft"
    assert inv["DRAFT_route"]["in_prompt"] is False


# ── THE GRAFT ──────────────────────────────────────────────────────────────

def _fake_draft(system, user):
    assert "Set up the best possible skill for <this>" in user
    return "# Skill: Test Route — v0.1 (GRAFT DRAFT)\n\n## When to use\nAlways."


def test_graft_writes_draft_with_provenance(env, monkeypatch):
    monkeypatch.setattr(scars, "_current_corridor", lambda: "aedelgard")
    scars.promote("Before deploying → verify by substance.")
    out = graft.graft("S001", _draft_fn=_fake_draft)
    assert out.startswith("Grafted")
    drafts = list((env / "skills").glob("DRAFT_*.md"))
    assert len(drafts) == 1
    body = drafts[0].read_text(encoding="utf-8")
    assert "GRAFT provenance: scar S001" in body
    assert "corridor: aedelgard" in body


def test_graft_unknown_scar_fails_cleanly(env):
    assert graft.graft("S099", _draft_fn=_fake_draft).startswith("FAILED")


def test_graft_rejects_malformed_draft(env):
    scars.promote("Before X → check Y.")
    out = graft.graft("S001", _draft_fn=lambda s, u: "sorry, I cannot")
    assert out.startswith("FAILED")


def test_naked_prompt_honest_about_thin_evidence(env):
    scars.promote("Before X → check Y.")
    user = graft._naked_user_prompt(scars.list_scars()[0], [])
    assert "NO INCIDENT RECORDS RETRIEVABLE" in user


# ── Detection: the whisper never raises ────────────────────────────────────

def test_scan_never_raises(env, monkeypatch):
    import harness.palace as palace
    monkeypatch.setattr(palace, "_drawers_collection",
                        lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert scars.scan_wound_class("anything") is None


# ── The Tower: /api/compass carries the chart ──────────────────────────────

def _client(tmp_path):
    agent = MagicMock()
    agent.memory = _mm(tmp_path)
    app = create_tower(agent, scheduler=MagicMock())
    app.config["TESTING"] = True
    return app.test_client()


def test_api_compass_carries_scars(env):
    scars.promote("Before X → check Y.")
    c = _client(env)
    d = c.get("/api/compass").get_json()
    assert d["scars_cap"] == scars.MAX_SCARS
    assert d["scars"][0]["id"] == "S001"


def test_chart_overlay_present_in_template():
    assert 'id="chartOvl"' in TPL
    assert 'id="chartReefs"' in TPL
    assert "Charted reefs" in TPL


# ── THE MENDED CHART (v0.21.16): the overlay wires AFTER the DOM ───────────
# v0.21.15 wound: an immediate IIFE at parse time referenced chartClose,
# which lives below the script block — TypeError killed the ENTIRE page
# script (no history restore, no compass, no ledger). The mind looked
# newborn; only the window was dead.

def test_chart_init_is_deferred_and_guarded():
    assert "function _initChartOvl()" in TPL
    # 2026-10-22: the chart init is now invoked through the _aeLocal registry
    # from _initAspects() rather than a literal `_initChartOvl();` call. The
    # invariant — chart wiring runs AFTER the DOM, joined to the aspect inits —
    # is unchanged; assert that linkage, not the old call-site spelling.
    assert "window._aeLocal.initChart()" in TPL  # joined to the DOM-ready aspect inits
    # the null guard that keeps a missing node from killing the page script
    assert "if(!ovl) return;" in TPL
    # the wound itself must not return: no immediate IIFE around chart wiring
    import re as _re
    assert not _re.search(r"\(function\(\)\{\s*var ovl=document\.getElementById\('chartOvl'", TPL)


def test_chart_overlay_markup_after_script_is_tolerated():
    # the overlay may live below the script — init runs on DOMContentLoaded
    assert TPL.index("function _initChartOvl()") < TPL.index('id="chartOvl"')
