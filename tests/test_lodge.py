"""THE LODGE & THE CONSTITUTION (v0.21.14).

Specification (2026-07-18): "What I want to see is a new command 'Skills' …
allows me to see each skill and whether or not they're a part of the prompt
(selectable would be awesome) — where the one skill we should ALWAYS respect
and in terms of UI not be able to change are the mempalace instructions."
And, definitively: "MemPalace is definitely part of the CONSTITUTION."

Covers: the constitution module (articles, hash pin, un-benchable), the
eyes-open soul migration (pristine stripped / modified left verbatim /
idempotent), the bench (user toggle, audible, file-preserving), the
inventory, and the Tower routes.
"""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import constitution  # noqa: E402
from harness.memory import ESSENCE, MemoryManager  # noqa: E402
from tower.app import create_tower  # noqa: E402

TPL = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")

SKILL_MD = """# Skill: demo-skill — v1.2
* Status: active

## When to use
When a demonstration is requested.

## Steps
1. Demonstrate.
"""

STALE_MD = """# Skill: old-skill — v1.0
* Status: stale

## When to use
Never anymore.
"""


def _mm(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    mm = MemoryManager(config_dir=str(cfg), memory_dir=str(tmp_path / "memory"))
    return mm


# ── The constitution itself ────────────────────────────────────────────────

def test_articles_and_pin():
    ids = [a["id"] for a in constitution.ARTICLES]
    assert ids == ["authority", "essence", "sovereignty", "palace_protocol", "toolbelt", "pills", "links", "skill_doctrine", "scar_doctrine", "workshop"]
    h = constitution.text_hash()
    assert len(h) == 64 and int(h, 16)  # sha256 hex
    assert constitution.text_hash() == h  # stable
    # Every article id comes from ARTICLES itself (no bolted-on ids): what
    # rides the prompt is what the pin hashes and the Lodge shows.
    assert constitution.ARTICLE_IDS == frozenset(ids)
    pills = next(a for a in constitution.ARTICLES if a["id"] == "pills")
    assert pills["text"] == constitution.PILLS
    assert constitution.ESSENCE == ESSENCE  # one home, re-exported


def test_palace_protocol_rides_the_stable_block(tmp_path):
    mm = _mm(tmp_path)
    text = mm.build_stable_text()
    assert text.startswith("導 · करुणा · 誠 · 冒 · 助 · विवेक")  # opening precedes doctrine
    assert "# The Constitution — The Palace Protocol" in text
    assert "palace_search" in text  # the discipline itself, in the prompt
    # and it is there even with NO soul file at all — code-owned:
    assert not (tmp_path / "config" / "SOUL.md").exists()


def test_newborn_seed_carries_no_legacy_section():
    seed = (ROOT / "config" / "SOUL.md").read_text(encoding="utf-8")
    assert "## The Palace Protocol (non-negotiable)" not in seed


# ── Migration: the foremere and the past ──────────────────────────────────

def test_migrate_strips_pristine_section(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    soul = "# Me\n\nSome soul.\n\n" + constitution._LEGACY_SECTION + \
           "\n---\n\n_footer_\n"
    (cfg / "SOUL.md").write_text(soul, encoding="utf-8")
    assert constitution.migrate_soul(cfg) is True
    after = (cfg / "SOUL.md").read_text(encoding="utf-8")
    assert "## The Palace Protocol" not in after
    assert "Some soul." in after and "_footer_" in after  # user text intact
    assert "\n\n\n" not in after  # whitespace collapsed
    # idempotent: second run is a no-op
    assert constitution.migrate_soul(cfg) is False


def test_migrate_leaves_modified_section_verbatim(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    modified = constitution._LEGACY_SECTION.replace(
        "Never guess.", "Never guess. I added my own words here.")
    soul = "# Me\n\n" + modified
    (cfg / "SOUL.md").write_text(soul, encoding="utf-8")
    assert constitution.migrate_soul(cfg) is False
    assert (cfg / "SOUL.md").read_text(encoding="utf-8") == soul  # untouched


def test_migrate_never_fatal(tmp_path):
    assert constitution.migrate_soul(tmp_path / "nowhere") is False


# ── The bench ──────────────────────────────────────────────────────────────

def test_bench_removes_from_index_but_keeps_file(tmp_path):
    mm = _mm(tmp_path)
    (mm.skills_dir / "demo-skill.md").write_text(SKILL_MD, encoding="utf-8")
    assert "demo-skill" in (mm._load_skill_index() or "")
    assert mm.set_skill_bench("demo-skill", True) is True
    assert mm._load_skill_index() is None  # out of the prompt
    assert (mm.skills_dir / "demo-skill.md").exists()  # file untouched
    inv = mm.skill_inventory()
    assert inv[0]["benched"] is True and inv[0]["in_prompt"] is False
    # audible: the daily log heard it
    logs = list(Path(mm.memory_dir).glob("*.md"))
    assert logs and "benched" in logs[0].read_text(encoding="utf-8")
    # unbench restores
    assert mm.set_skill_bench("demo-skill", False) is True
    assert "demo-skill" in (mm._load_skill_index() or "")


def test_bench_unknown_slug_refused(tmp_path):
    mm = _mm(tmp_path)
    assert mm.set_skill_bench("ghost", True) is False


def test_malformed_bench_file_ignored(tmp_path):
    mm = _mm(tmp_path)
    (mm.skills_dir / "demo-skill.md").write_text(SKILL_MD, encoding="utf-8")
    mm._bench_path().write_text("not json", encoding="utf-8")
    assert "demo-skill" in (mm._load_skill_index() or "")  # forgiving


def test_inventory_shows_stale_and_weights(tmp_path):
    mm = _mm(tmp_path)
    (mm.skills_dir / "demo-skill.md").write_text(SKILL_MD, encoding="utf-8")
    (mm.skills_dir / "old-skill.md").write_text(STALE_MD, encoding="utf-8")
    inv = {s["slug"]: s for s in mm.skill_inventory()}
    assert inv["demo-skill"]["in_prompt"] is True
    assert inv["old-skill"]["status"] == "stale"
    assert inv["old-skill"]["in_prompt"] is False  # mind's own verdict
    assert inv["demo-skill"]["playbook_tokens"] > inv["demo-skill"]["index_tokens"]
    assert inv["demo-skill"]["trigger"].startswith("When a demonstration")


# ── The Tower routes ───────────────────────────────────────────────────────

def _app(tmp_path):
    agent = MagicMock()
    agent.memory = _mm(tmp_path)
    (agent.memory.skills_dir / "demo-skill.md").write_text(
        SKILL_MD, encoding="utf-8")
    app = create_tower(agent, scheduler=MagicMock())
    app.config["TESTING"] = True
    return app.test_client()


def test_api_lodge(tmp_path):
    c = _app(tmp_path)
    r = c.get("/api/lodge")
    assert r.status_code == 200
    d = r.get_json()
    assert d["constitution"]["hash"] == constitution.text_hash()
    assert [a["id"] for a in d["constitution"]["articles"]] == \
        ["authority", "essence", "sovereignty", "palace_protocol", "toolbelt", "pills", "links", "skill_doctrine", "scar_doctrine", "workshop"]
    assert d["skills"][0]["slug"] == "demo-skill"


def test_api_bench_flips_and_refuses(tmp_path):
    c = _app(tmp_path)
    r = c.post("/api/lodge/bench",
               json={"slug": "demo-skill", "benched": True})
    assert r.status_code == 200
    assert r.get_json()["skills"][0]["benched"] is True
    # the constitution is not benchable — by construction
    r = c.post("/api/lodge/bench",
               json={"slug": "palace_protocol", "benched": True})
    assert r.status_code == 400
    r = c.post("/api/lodge/bench", json={"slug": "ghost", "benched": True})
    assert r.status_code == 404


def test_template_carries_the_lodge():
    assert 'id="aspSkills"' in TPL
    assert 'id="skillsOvl"' in TPL
    assert "/api/lodge" in TPL
    assert "_initSkillsOvl()" in TPL
