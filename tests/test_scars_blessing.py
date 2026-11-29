"""THE BLESSING (2026-10-01): scars + their drafted skills surfaced in the
Tower menu, with a human Bless / Dismiss.

"It would be very cool if I can see Scars in the Aedelgard menu ... review the
skill and the motivating reason (the scar itself) and simply click a 'Bless'
button to make it an actual skill instead." - 2026-10-01.

Pins: a draft is listed WITH its motivating scar; a draft whose scar was
retired is an ORPHAN and cannot be blessed; bless renames DRAFT_x -> x and
never overwrites; dismiss keeps the file under skills/_dismissed/; no slug
can escape skills/; every act speaks into the daily log.
"""
from pathlib import Path

import pytest

from harness import graft, scars

SCAR_LINE = ("- [S007 | promoted 2026-10-01 | corridor: self-optimize] "
             "Before X -> check Y. (3 incidents)")
DRAFT_BODY = "# Skill: check-y - v0.1 (GRAFT DRAFT)\n\nDo Y before X.\n"


@pytest.fixture
def mind(tmp_path, monkeypatch):
    cfg, mem, sk = tmp_path / "config", tmp_path / "memory", tmp_path / "skills"
    for d in (cfg, mem, sk):
        d.mkdir()
    (cfg / "SCARS.md").write_text(
        f"# SCARS\n\n{scars.BEGIN}\n{SCAR_LINE}\n{scars.END}\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_SCARS_FILE", str(cfg / "SCARS.md"))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(mem))
    monkeypatch.setenv("AEDELGARD_SKILLS_DIR", str(sk))
    monkeypatch.setattr(graft, "_gather_evidence", lambda text: [])
    assert [s["id"] for s in scars.list_scars()] == ["S007"]
    msg = graft.graft("S007", _draft_fn=lambda system, user: DRAFT_BODY)
    assert "Grafted S007" in msg, msg
    return tmp_path


def _log(mind) -> str:
    return "".join(p.read_text(encoding="utf-8") for p in (mind / "memory").glob("*.md"))


def test_draft_is_listed_with_its_motivating_scar(mind):
    drafts = graft.list_drafts()
    assert len(drafts) == 1
    d = drafts[0]
    assert d["slug"].startswith("DRAFT_") and d["target"] == d["slug"][6:]
    assert d["scar_id"] == "S007" and d["scar"]["text"].startswith("Before X")
    assert d["orphan"] is False and d["evidence"] == 0
    assert "Do Y before X." in d["content"]


def test_bless_makes_it_an_active_skill(mind):
    slug = graft.list_drafts()[0]["slug"]
    msg = graft.bless(slug, by="tester")
    assert msg.startswith("Blessed"), msg
    target = mind / "skills" / f"{slug[6:]}.md"
    assert target.is_file() and not (mind / "skills" / f"{slug}.md").exists()
    text = target.read_text(encoding="utf-8")
    assert "(GRAFT DRAFT)" not in text and "(blessed " in text
    assert "GRAFT provenance: scar S007" in text, "blessing must keep provenance"
    assert graft.list_drafts() == []
    assert "GRAFT BLESSED" in _log(mind) and "by tester" in _log(mind)


def test_bless_never_overwrites(mind):
    slug = graft.list_drafts()[0]["slug"]
    existing = mind / "skills" / f"{slug[6:]}.md"
    existing.write_text("# my own skill\n", encoding="utf-8")
    assert graft.bless(slug).startswith("FAILED")
    assert existing.read_text(encoding="utf-8") == "# my own skill\n"
    assert len(graft.list_drafts()) == 1


def test_dismiss_keeps_a_trace(mind):
    slug = graft.list_drafts()[0]["slug"]
    assert graft.dismiss(slug, reason="naked eyes wrong").startswith("Dismissed")
    assert graft.list_drafts() == []
    kept = list((mind / "skills" / "_dismissed").glob(f"{slug}_*.md"))
    assert len(kept) == 1 and "Do Y before X." in kept[0].read_text(encoding="utf-8")
    assert "GRAFT DISMISSED" in _log(mind) and "naked eyes wrong" in _log(mind)


def test_retired_scar_leaves_an_orphan_that_cannot_be_blessed(mind):
    scars.retire("S007", "false premise")
    d = graft.list_drafts()[0]
    assert d["orphan"] is True and d["scar"] is None
    assert "orphan" in graft.bless(d["slug"])
    assert not (mind / "skills" / f"{d['target']}.md").exists()
    assert graft.dismiss(d["slug"]).startswith("Dismissed")


@pytest.mark.parametrize("bad", ["../SCARS", "DRAFT_../../x", "DRAFT_a/b", "skill", "",
                                 "DRAFT_A", "DRAFT_x\\..\\y", "C:/DRAFT_x"])
def test_no_slug_escapes_skills_dir(mind, bad):
    assert graft.bless(bad).startswith("FAILED")
    assert graft.dismiss(bad).startswith("FAILED")


def test_tower_routes_list_bless_and_refuse(mind):
    from tower.app import create_tower
    c = create_tower(agent=None, scheduler=None).test_client()
    r = c.get("/api/scars")
    assert r.status_code == 200
    j = r.get_json()
    assert [s["id"] for s in j["scars"]] == ["S007"] and len(j["drafts"]) == 1
    slug = j["drafts"][0]["slug"]
    assert c.post("/api/scars/explode", json={"slug": slug}).status_code == 404
    assert c.post("/api/scars/bless", json={"slug": "../x"}).status_code == 400
    r = c.post("/api/scars/bless", json={"slug": slug})
    assert r.status_code == 200 and r.get_json()["drafts"] == []
    assert (mind / "skills" / f"{slug[6:]}.md").is_file()
    assert "via Tower" in _log(mind)


def test_menu_shows_scars_with_a_badge(mind):
    from tower.app import create_tower
    page = Path(__file__).resolve().parents[1] / "tower" / "templates" / "chat.html"
    html = page.read_text(encoding="utf-8")
    assert 'id="aspScars"' in html and 'id="scarBadge"' in html and 'id="scarsOvl"' in html
    assert "_initScarsOvl();" in html and "/api/scars/" in html
