"""The Mind page's two writes (tower/mind_routes.py).

    POST /api/lodge/remove  {"slug"}        sets one of the mind's own skills aside
                                            into skills/_removed/ (kept, never erased)
    POST /api/scars/retire  {"id", reason}  retires one lesson, spoken into the daily log

Both answer with the list the page redraws from. Neither reaches outside the
mind's own skills/ folder or its scars file.
"""
from __future__ import annotations

import json

import pytest

from _prompt_body import make_tower

SCARS = (
    "# SCARS\n\n<!-- scars:begin -->\n"
    "- [S001 | promoted 2026-11-01] Check the baseline before blaming the change.\n"
    "- [S002 | promoted 2026-11-09 | corridor: release] Never cut a version on a red gate.\n"
    "<!-- scars:end -->\n"
)


@pytest.fixture
def tower(monkeypatch):
    root, memory, client = make_tower(traced=0)
    (root / "skills" / "audit_ui_panels.md").write_text(
        "# Skill: audit_ui_panels\n\n**Purpose:** walk every panel\n", encoding="utf-8")
    (root / "config" / "SCARS.md").write_text(SCARS, encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_SCARS_FILE", str(root / "config" / "SCARS.md"))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(root / "memory"))
    return root, memory, client


def _slugs(payload):
    return [s["slug"] for s in payload["skills"]]


def test_removing_a_skill_sets_the_file_aside_and_drops_it_from_the_inventory(tower):
    root, memory, client = tower
    memory.set_skill_bench("audit_ui_panels", True)

    r = client.post("/api/lodge/remove", json={"slug": "audit_ui_panels"})

    assert r.status_code == 200
    assert _slugs(r.get_json()) == ["walk"]
    assert not (root / "skills" / "audit_ui_panels.md").exists()
    kept = list((root / "skills" / "_removed").glob("audit_ui_panels_*.md"))
    assert len(kept) == 1 and "walk every panel" in kept[0].read_text(encoding="utf-8")
    bench = json.loads((root / "skills" / "_bench.json").read_text(encoding="utf-8"))
    assert bench["benched"] == []                      # a removed skill leaves no bench entry behind
    log = "".join(p.read_text(encoding="utf-8") for p in (root / "memory").glob("*.md"))
    assert "audit_ui_panels" in log and "_removed" in log


@pytest.mark.parametrize("slug", ["", "nope", "../config/SOUL", "..\\config\\SOUL", "ext:walk", "README", "_bench"])
def test_remove_refuses_anything_that_is_not_one_of_the_minds_own_skills(tower, slug):
    root, _, client = tower
    (root / "skills" / "README.md").write_text("about this folder\n", encoding="utf-8")

    r = client.post("/api/lodge/remove", json={"slug": slug})

    assert r.status_code == 404
    assert (root / "config" / "SOUL.md").exists()
    assert (root / "skills" / "README.md").exists()
    assert (root / "skills" / "walk.md").exists()


def test_retiring_a_lesson_removes_only_that_one_and_logs_it(tower):
    root, _, client = tower

    r = client.post(
        "/api/scars/retire",
        json={"id": "S001", "reason": "no longer applies"},
        headers={"X-Aedelgard-Approval-Token": client.application.config["APPROVAL_TOKEN"]},
    )

    assert r.status_code == 200
    assert [s["id"] for s in r.get_json()["scars"]] == ["S002"]
    text = (root / "config" / "SCARS.md").read_text(encoding="utf-8")
    assert "S001" not in text and "S002" in text
    log = "".join(p.read_text(encoding="utf-8") for p in (root / "memory").glob("*.md"))
    assert "SCAR RETIRED [S001]" in log and "no longer applies" in log and "the human" in log


def test_retiring_an_unknown_lesson_changes_nothing(tower):
    root, _, client = tower

    r = client.post("/api/scars/retire", json={"id": "S777"})

    assert r.status_code == 404
    assert (root / "config" / "SCARS.md").read_text(encoding="utf-8") == SCARS


def test_the_blessing_routes_still_answer_as_before(tower):
    _, _, client = tower
    assert client.post("/api/scars/nonsense", json={}).status_code == 404
    assert client.post("/api/scars/ladder", json={}).status_code == 405
