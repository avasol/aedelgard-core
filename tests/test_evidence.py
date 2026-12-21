"""Evidence on every self-made change (harness/evidence.py).

The outside judge for a scar is the person's corrections: near ones filed after
the promotion day mean the mistake came back. A checked scar counts its catches;
an unchecked one is never offered for retirement for its silence. A skill counts
its opens and runs. Offers come back at goodnight at most every REOFFER_DAYS.
"""
from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

from harness import evidence, skill_usage

TODAY = date(2026, 12, 20)


def _scars(root: Path, lines: list[str]) -> None:
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "SCARS.md").write_text("# Scar Tissue\n\n" + "\n".join(lines) + "\n", encoding="utf-8")


def _check(root: Path, scar_id: str) -> None:
    (root / "config" / "scar_predicates.json").write_text(json.dumps({"predicates": [
        {"scar_id": scar_id, "command_regex": "x", "check_cmd": ["true"]}]}), encoding="utf-8")


class FakeCol:
    """A drawers collection that answers every query with the same drawers."""

    def __init__(self, drawers):
        self.drawers = drawers  # [(doc, distance, meta)]
        self.queries = []

    def query(self, query_texts, n_results):
        self.queries.append(query_texts[0])
        return {"documents": [[d for d, _, _ in self.drawers]],
                "distances": [[x for _, x, _ in self.drawers]],
                "metadatas": [[m for _, _, m in self.drawers]]}


def _correction(day: str, src: str, dist: float = 0.2, origin: str = "correction"):
    return (f"# Agent-filed drawer\n\n- filed: {day}T10-00-00\n- origin: {origin}\n\n---\n\nwrong again",
            dist, {"source_file": src, "origin": origin})


def test_corrections_before_and_after_promotion_are_counted(tmp_path):
    _scars(tmp_path, ["- [S001 | 2026-11-01 | 🧭 core] Before git push -> check the remote"])
    col = FakeCol([
        _correction("2026-10-20", "a"), _correction("2026-11-01", "b"),   # on/before: the wound that made it
        _correction("2026-11-15", "c"),                                   # after: it came back
        _correction("2026-11-16", "c"),                                   # same source, counted once
        _correction("2026-11-17", "d", dist=0.9),                         # too far to be the same wound
        _correction("2026-11-18", "e", origin="note"),                    # not a correction
    ])
    out = evidence.count_corrections(tmp_path, col=col, today=TODAY)
    assert out == {"as_of": "2026-12-20", "scars": {"S001": {"before": 2, "after": 1}}}
    assert col.queries == ["Before git push -> check the remote"]
    cached = json.loads((tmp_path / "memory" / "scar_corrections.json").read_text(encoding="utf-8"))
    assert cached == out


def test_filed_at_metadata_wins_over_the_header(tmp_path):
    _scars(tmp_path, ["- [S001 | 2026-11-01 | 🧭 core] Rule"])
    doc, dist, meta = _correction("2026-10-01", "a")
    meta = dict(meta, filed_at="2026-11-20T09:00:00")
    out = evidence.count_corrections(tmp_path, col=FakeCol([(doc, dist, meta)]), today=TODAY)
    assert out["scars"]["S001"] == {"before": 0, "after": 1}


def test_no_palace_counts_nothing(tmp_path):
    _scars(tmp_path, ["- [S001 | 2026-11-01 | 🧭 core] Rule"])

    class Broken:
        def query(self, **_):
            raise RuntimeError("no palace")

    assert evidence.count_corrections(tmp_path, col=Broken(), today=TODAY) == {}
    assert not (tmp_path / "memory" / "scar_corrections.json").exists()


def test_scar_verdicts(tmp_path):
    _scars(tmp_path, ["- [S001 | 2026-11-01 | 🧭 core] Held rule",
                      "- [S002 | 2026-11-01 | 🧭 core] Leaking rule",
                      "- [S003 | 2026-11-01 | 🧭 core] Never counted"])
    corr = {"as_of": "2026-12-20", "scars": {"S001": {"before": 3, "after": 0},
                                             "S002": {"before": 3, "after": 2}}}
    rows = {r["id"]: r for r in evidence.scar_evidence(tmp_path, TODAY, corrections=corr)}
    assert rows["S001"]["verdict"] == "holding"
    assert rows["S001"]["line"].startswith("Holding: 3 corrections like it before it was promoted, none since.")
    assert rows["S002"]["verdict"] == "returning"
    assert "came back: 2 corrections" in rows["S002"]["line"]
    assert rows["S003"]["verdict"] is None
    assert "not counted yet" in rows["S003"]["line"]
    assert all("No check is attached" in r["line"] for r in rows.values())
    assert all(r["offer"] is None for r in rows.values())


def test_only_a_checked_idle_scar_is_offered(tmp_path):
    _scars(tmp_path, ["- [S001 | 2026-06-01 | 🧭 core] Checked, idle",
                      "- [S002 | 2026-06-01 | 🧭 core] Unchecked, idle"])
    _check(tmp_path, "S001")
    rows = {r["id"]: r for r in evidence.scar_evidence(tmp_path, TODAY, corrections={})}
    assert rows["S001"]["offer"] == "retire"
    assert "caught nothing for 202 days. Offered for retirement." in rows["S001"]["line"]
    assert rows["S002"]["offer"] is None


def test_skill_evidence_counts_and_offers(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    for slug in ("fresh", "idle", "pinned", "never"):
        (skills / f"{slug}.md").write_text(f"# {slug}\n", encoding="utf-8")
    (skills / "DRAFT_x.md").write_text("# draft\n", encoding="utf-8")
    (skills / ".usage.json").write_text(json.dumps({
        "fresh": {"view_count": 4, "use_count": 1, "last_viewed_at": "2026-12-18T10:00:00+00:00",
                  "last_used_at": "2026-12-10T10:00:00+00:00", "first_seen_at": "2026-11-01T00:00:00+00:00"},
        "idle": {"view_count": 2, "last_viewed_at": "2026-10-01T10:00:00+00:00"},
        "pinned": {"pinned": True, "first_seen_at": "2026-01-01T00:00:00+00:00"},
        "never": {"first_seen_at": "2026-11-01T00:00:00+00:00"},
    }), encoding="utf-8")
    rows = {r["slug"]: r for r in evidence.skill_evidence(skills, TODAY)}
    assert set(rows) == {"fresh", "idle", "pinned", "never"}
    assert rows["fresh"]["line"] == "Opened 4 times, run once, last on 2026-12-18."
    assert rows["fresh"]["offer"] is None
    assert rows["idle"]["offer"] == "retire" and rows["idle"]["days_idle"] == 80
    assert rows["never"]["offer"] == "retire"
    assert rows["never"]["line"].startswith("Never opened since use was first counted.")
    assert rows["pinned"]["offer"] is None and rows["pinned"]["kept"] == "pinned"
    assert "kept on purpose (pinned)" in rows["pinned"]["line"]


def test_skill_without_usage_entry_ages_from_its_file(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    f = skills / "old.md"
    f.write_text("# old\n", encoding="utf-8")
    t = 1_760_000_000  # 2025-10-09
    os.utime(f, (t, t))
    (row,) = evidence.skill_evidence(skills, TODAY)
    assert row["offer"] == "retire" and row["days_idle"] > 400


def test_goodnight_note_offers_once_per_window(tmp_path, monkeypatch):
    _scars(tmp_path, ["- [S001 | 2026-06-01 | 🧭 core] Checked, idle",
                      "- [S002 | 2026-11-01 | 🧭 core] Leaking"])
    _check(tmp_path, "S001")
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "stale.md").write_text("# stale\n", encoding="utf-8")
    skill_usage.record_skill_view(skills, "stale")
    usage = skill_usage.load_usage(skills)
    usage["stale"]["last_viewed_at"] = "2026-10-01T00:00:00+00:00"
    (skills / ".usage.json").write_text(json.dumps(usage), encoding="utf-8")
    monkeypatch.setattr(evidence, "count_corrections", lambda root, today=None: {
        "as_of": "2026-12-20", "scars": {"S002": {"before": 3, "after": 1}}})

    note = evidence.goodnight_note(tmp_path, skills, TODAY)
    assert "came back despite scar S002 (1 since it was promoted)" in note
    assert "scar S001 (its check has caught nothing in 202 days)" in note
    assert "skill stale (not opened in 80 days)" in note
    assert "retire it only if they agree" in note
    assert evidence.goodnight_note(tmp_path, skills, date(2026, 12, 21)) == ""
    assert "S001" in evidence.goodnight_note(tmp_path, skills, date(2027, 1, 3))


def test_goodnight_note_is_empty_when_all_is_well(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, "count_corrections", lambda root, today=None: {})
    assert evidence.goodnight_note(tmp_path, tmp_path / "skills", TODAY) == ""
    assert not (tmp_path / "memory" / "evidence_offers.json").exists()


def test_api_scars_carries_evidence(tmp_path, monkeypatch):
    from flask import Flask
    from tower.app_scars import register_scars
    _scars(tmp_path, ["- [S001 | 2026-11-01 | 🧭 core] Rule"])
    monkeypatch.setenv("AEDELGARD_SCARS_FILE", str(tmp_path / "config" / "SCARS.md"))
    app = Flask(__name__)
    register_scars(app, _data_root=lambda: tmp_path)
    d = app.test_client().get("/api/scars").get_json()
    assert d["evidence"]["S001"]["checked"] is False
    assert "No check is attached" in d["evidence"]["S001"]["line"]


def test_skill_inventory_carries_evidence_for_the_minds_own_skills(tmp_path):
    from harness.memory import MemoryManager
    (tmp_path / "config").mkdir()
    (tmp_path / "memory").mkdir()
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "deploy-check.md").write_text("# deploy-check\n", encoding="utf-8")
    skill_usage.record_skill_view(tmp_path / "skills", "deploy-check")
    mm = MemoryManager(config_dir=str(tmp_path / "config"), memory_dir=str(tmp_path / "memory"))
    (row,) = [s for s in mm.skill_inventory() if s["slug"] == "deploy-check"]
    assert row["evidence"]["opened"] == 1 and row["evidence"]["offer"] is None


def test_crowded_unfiltered_top_still_finds_corrections_via_where_filter(tmp_path):
    """On a real 150k+ drawer palace, non-correction drawers quoting a scar can
    fill all 30 unfiltered slots; querying where={'origin': 'correction'} as
    well recovers near metadata-tagged corrections without losing header-only ones."""
    _scars(tmp_path, ["- [S005 | 2026-11-02 | 🧭 core] Test the shipped tree"])
    crowded = [
        (f"# Observation {i}\n\nquoting S005", 0.15, {"source_file": f"obs_{i}", "origin": "observation"})
        for i in range(30)
    ]
    filtered = [
        _correction("2026-10-15", "corr_before_1", dist=0.38),
        _correction("2026-11-02", "corr_before_2", dist=0.41),
        _correction("2026-12-04", "corr_after_1", dist=0.43),
    ]

    class CrowdedCol:
        def query(self, query_texts, n_results, where=None):
            rows = filtered if where == {"origin": "correction"} else crowded
            return {
                "documents": [[d for d, _, _ in rows]],
                "distances": [[x for _, x, _ in rows]],
                "metadatas": [[m for _, _, m in rows]],
            }

    out = evidence.count_corrections(tmp_path, col=CrowdedCol(), today=TODAY)
    assert out["scars"]["S005"] == {"before": 2, "after": 1}


def test_prose_mentioning_origin_correction_is_not_mistaken_for_a_header(tmp_path):
    """A mined conversation transcript without origin metadata that discusses
    'origin: correction' inline in prose must not be counted as a correction,
    while a legacy header line '- origin: correction' still counts."""
    _scars(tmp_path, ["- [S003 | 2026-10-19 | 🧭 core] Cite live source"])
    prose_mention = (
        "User asked how many drawers have origin: correction in sqlite.",
        0.22,
        {"source_file": "transcript_1", "filed_at": "2026-11-10T10:00:00"},
    )
    legacy_header = (
        "# Agent-filed drawer\n\n- filed: 2026-10-10T09-00-00\n- origin: correction\n\n---\n\nmissed live check",
        0.25,
        {"source_file": "legacy_1"},
    )
    out = evidence.count_corrections(tmp_path, col=FakeCol([prose_mention, legacy_header]), today=TODAY)
    assert out["scars"]["S003"] == {"before": 1, "after": 0}
