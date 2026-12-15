"""SCAR MOMENTS, server side: GET /api/scars/moments (tower/app_scars.py) and
harness/scars.py::predicate_fires_since, which feed the chat's remembrances."""
from __future__ import annotations

import json

import pytest
from flask import Flask

from harness import graft, scars
from tower.app_scars import register_scars

LINES = ("- [S003 | promoted 2026-09-02 | corridor: release] Before a release -> run the gate.\n"
         "- [S007 | promoted 2026-10-01] Before X -> check Y.\n")


def _row(ts, sid="S003", kind="scar_predicate", **kw):
    return json.dumps({"ts": ts, "kind": kind, "scar_id": sid, "name": "gate", "reason": "exit 1",
                       "command": "git push", "denied": True, "would_deny": False, **kw})


@pytest.fixture
def root(tmp_path, monkeypatch):
    cfg, sk, adj = tmp_path / "config", tmp_path / "skills", tmp_path / "memory" / "adjudicator"
    for d in (cfg, sk, adj):
        d.mkdir(parents=True)
    (cfg / "SCARS.md").write_text(f"# SCARS\n\n{scars.BEGIN}\n{LINES}{scars.END}\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_SCARS_FILE", str(cfg / "SCARS.md"))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("AEDELGARD_SKILLS_DIR", str(sk))
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path / "no-palace"))
    monkeypatch.setattr(graft, "_gather_evidence", lambda text: [])
    assert "Grafted S007" in graft.graft("S007", _draft_fn=lambda s, u: "# Skill: check-y\n\nDo Y before X.\n")
    (adj / "2026-12-14.jsonl").write_text(_row("2026-12-14T09:00:00+00:00") + "\n", encoding="utf-8")
    (adj / "2026-12-15.jsonl").write_text("\n".join([
        "not json",
        _row("2026-12-15T10:00:00+00:00", kind="preflight"),
        _row("2026-12-15T11:00:00+00:00", denied=False, would_deny=True),
        _row("2026-12-15T12:00:00+00:00", sid="S007"),
    ]) + "\n", encoding="utf-8")
    return tmp_path


def test_fires_since_keeps_only_predicate_rows_after_the_mark_oldest_first(root):
    out = scars.predicate_fires_since(root, "2026-12-15T10:30:00+00:00")
    assert [(f["scar_id"], f["denied"], f["would_deny"]) for f in out] == [("S003", False, True), ("S007", True, False)]
    assert out[0]["command"] == "git push" and out[0]["ts"].startswith("2026-12-15T11:00")


def test_fires_since_without_a_mark_reads_the_last_days_only(root):
    assert len(scars.predicate_fires_since(root)) == 3
    assert len(scars.predicate_fires_since(root, days=1)) == 2


def test_fires_since_never_raises_on_a_missing_trail_or_a_bad_mark(tmp_path):
    assert scars.predicate_fires_since(tmp_path / "nowhere", "yesterday") == []


def test_moments_route_lists_scars_with_their_draft_and_the_new_fires(root):
    app = Flask(__name__)
    register_scars(app, _data_root=lambda: root)
    d = app.test_client().get("/api/scars/moments?since=2026-12-15T11:30:00%2B00:00").get_json()
    assert d["now"]
    assert {s["id"]: s["draft"] for s in d["scars"]} == {"S003": None, "S007": "DRAFT_before-x-check-y"}
    assert [f["scar_id"] for f in d["fires"]] == ["S007"]


def test_moments_route_without_a_data_root_still_answers(root):
    app = Flask(__name__)
    register_scars(app)
    d = app.test_client().get("/api/scars/moments").get_json()
    assert d["fires"] == [] and len(d["scars"]) == 2 and d["scars_ok"] is True


def test_moments_route_marks_scars_ok_false_when_list_scars_raises(root, monkeypatch):
    app = Flask(__name__)
    register_scars(app, _data_root=lambda: root)
    monkeypatch.setattr(scars, "list_scars", lambda: (_ for _ in ()).throw(OSError("busy")))
    r = app.test_client().get("/api/scars/moments")
    assert r.status_code == 200
    d = r.get_json()
    assert d["scars"] == [] and d["scars_ok"] is False

