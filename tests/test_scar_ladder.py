"""PROTECTED — job scar-ladder-1 (docs/SPEC_palace_convoy.md §11).

The escalation ladder as data: correction -> pattern notice -> standing
instruction (a scar) -> skill -> code guard. A pure builder over what the body
already keeps, honest about the rungs it does not record."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SCARS = [
    {"id": "S001", "date": "2026-03-01", "corridor": "lighthouse", "text": "Before a deploy, read the diff."},
    {"id": "S002", "date": "2026-03-09", "corridor": "", "text": "Never trust a green suite you did not watch run."},
    {"id": "S003", "date": "2026-04-02", "corridor": "orchard", "text": "Check the clock before scheduling."},
]
DRAFTS = [{"slug": "DRAFT_read-the-diff", "target": "read-the-diff", "scar_id": "S001", "orphan": False},
          {"slug": "DRAFT_lost", "target": "lost", "scar_id": "S999", "orphan": True}]
SKILLS = [{"slug": "watch-it-run", "scar_id": "S002"}]


def _build(**kw):
    from harness.scar_ladder import build
    args = dict(scars=SCARS, drafts=DRAFTS, skills=SKILLS, corrections=14, max_scars=12)
    args.update(kw)
    return build(**args)


def test_five_rungs_in_order_with_honest_counts():
    rungs = _build()["rungs"]
    assert [(r["key"], r["label"]) for r in rungs] == [
        ("correction", "Correction"), ("notice", "Pattern notice"), ("instruction", "Standing instruction"),
        ("skill", "Skill"), ("guard", "Code guard")]
    by = {r["key"]: r for r in rungs}
    assert (by["correction"]["count"], by["correction"]["recorded"]) == (14, True)
    assert (by["instruction"]["count"], by["skill"]["count"]) == (3, 2)        # S001's draft + S002's skill
    # the body keeps no record of notices or graduated guards: say so, do not show zero
    for key in ("notice", "guard"):
        assert by[key]["count"] is None and by[key]["recorded"] is False


def test_each_scar_stands_on_the_highest_rung_it_has_reached():
    out = _build()
    assert [(s["id"], s["rung"], s["skill"]) for s in out["scars"]] == [
        ("S001", "skill", {"slug": "DRAFT_read-the-diff", "state": "draft"}),
        ("S002", "skill", {"slug": "watch-it-run", "state": "blessed"}),
        ("S003", "instruction", None)]
    assert out["scars"][0]["text"] == SCARS[0]["text"] and out["scars"][0]["corridor"] == "lighthouse"
    assert out["orphans"] == [{"slug": "DRAFT_lost", "scar_id": "S999", "state": "draft"}]
    assert out["cap"] == {"used": 3, "max": 12}


def test_unknown_correction_count_is_unrecorded_not_zero():
    by = {r["key"]: r for r in _build(corrections=None)["rungs"]}
    assert by["correction"]["count"] is None and by["correction"]["recorded"] is False
    empty = _build(scars=[], drafts=[], skills=[], corrections=0)
    assert empty["scars"] == [] and empty["cap"] == {"used": 0, "max": 12}
    assert {r["key"]: r["count"] for r in empty["rungs"]}["correction"] == 0


def test_blessed_reads_provenance_from_the_skills_folder(tmp_path):
    from harness.scar_ladder import blessed
    # the exact provenance line harness/graft.py writes (graft._PROV_RE reads it)
    prov = ("<!-- GRAFT provenance: scar S002 (2026-03-09) | drafted 2026-03-10 09:00 "
            "by naked prompt | evidence: 3 -->\n# Watch it run\n")
    from harness import graft
    assert graft._PROV_RE.search(prov), "fixture must match the real provenance format"
    (tmp_path / "watch-it-run.md").write_text(prov, encoding="utf-8")
    (tmp_path / "DRAFT_read-the-diff.md").write_text(prov.replace("S002", "S001"), encoding="utf-8")
    (tmp_path / "handwritten.md").write_text("# No provenance\n", encoding="utf-8")
    assert blessed(tmp_path) == [{"slug": "watch-it-run", "scar_id": "S002"}]     # drafts and unsourced skills excluded
    assert blessed(tmp_path / "missing") == []


def test_route_builds_from_the_live_sources(monkeypatch):
    from harness import graft, scar_ladder, scars
    from tower.app import create_tower
    root = Path(tempfile.mkdtemp(prefix="ae-ladder-"))
    (root / "config").mkdir()
    (root / "memory").mkdir()
    agent = MagicMock()
    agent.memory.config_dir, agent.memory.memory_dir = str(root / "config"), str(root / "memory")
    monkeypatch.setattr(scars, "list_scars", lambda: SCARS)
    monkeypatch.setattr(graft, "list_drafts", lambda: DRAFTS)
    monkeypatch.setattr(scar_ladder, "blessed", lambda *a, **k: SKILLS)
    client = create_tower(agent=agent, scheduler=None).test_client()
    body = client.get("/api/scars/ladder").get_json()
    assert [r["key"] for r in body["rungs"]] == ["correction", "notice", "instruction", "skill", "guard"]
    assert [s["rung"] for s in body["scars"]] == ["skill", "skill", "instruction"]
    assert body["cap"]["max"] == scars.MAX_SCARS
    assert client.post("/api/scars/ladder").status_code == 405
