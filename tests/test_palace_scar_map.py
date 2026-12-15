"""Scars on the palace map (harness/scar_map.py, GET /api/palace/scars).

A REAL Chroma palace on disk (invented text, explicit vectors: no embedding
model) and a real adjudicator trail, because the build reads both as written."""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

chromadb = pytest.importorskip("chromadb")

from harness import scar_map as sm, scars  # noqa: E402

# Drawers: (id, room, corridor, filed_at, text). Local naive time, as mempalace files it.
DRAWERS = [
    ("w1", "garden", "lighthouse", "2026-11-02T09:00:00", "Pushed with a private name in the commit. Corrected."),
    ("w2", "garden", "lighthouse", "2026-11-04T10:00:00", "Again a private name reached a public repo."),
    ("d1", "garden", "lighthouse", "2026-11-05T11:00:00", "Decision: promoted S004 after the third private-name push."),
    ("d0", "garden", "lighthouse", "2026-10-01T08:00:00", "An old note that also names S004 before it existed."),
    ("x1", "letters", "orchard", "2026-11-20T14:00:00", "Drafted the orchard release notes."),
    ("x2", "letters", "orchard", "2026-11-20T16:30:00", "Filed after the fire: later that afternoon."),
    ("x3", "garden", "", "2026-11-25T08:15:00", "Morning note with no heading open."),
    ("y1", "garden", "lighthouse", "2026-11-12T12:00:00", "A drawer filed on the day the rm scar was promoted."),
]
SCARS_MD = """# SCARS
<!-- scars:begin -->
- [S004 | promoted 2026-11-05 | corridor: lighthouse] Before git push to a public repo -> check for private names.
- [S007 | promoted 2026-11-12 | corridor: lighthouse] Before rm -rf -> name the directory.
<!-- scars:end -->
"""


def _utc(local: str) -> str:
    """A local naive time as the adjudicator writes it: UTC, aware."""
    return datetime.fromisoformat(local).astimezone().astimezone(timezone.utc).isoformat()


REGISTRY = [
    {"name": "lighthouse", "opened_at": datetime.fromisoformat("2026-10-01T00:00:00").astimezone().isoformat(),
     "closed_at": datetime.fromisoformat("2026-11-15T00:00:00").astimezone().isoformat()},
    {"name": "orchard", "opened_at": datetime.fromisoformat("2026-11-15T00:00:00").astimezone().isoformat(),
     "closed_at": datetime.fromisoformat("2026-11-22T00:00:00").astimezone().isoformat()},
]
FIRES = [  # (scar, local time, denied)
    ("S004", "2026-11-20T15:00:00", True),
    ("S004", "2026-11-20T17:00:00", False),
    ("S004", "2026-11-25T09:00:00", False),
    ("S004", "2026-11-28T09:00:00", True),     # nothing filed that day
    ("S002", "2026-11-25T10:00:00", True),     # a retired scar's crossing
]


@pytest.fixture()
def body(tmp_path, monkeypatch):
    path = tmp_path / "palace"
    path.mkdir()
    col = chromadb.PersistentClient(path=str(path)).get_or_create_collection("mempalace_drawers")
    col.add(ids=[d[0] for d in DRAWERS], embeddings=[[float(i), 1.0, 0.5] for i in range(len(DRAWERS))],
            documents=[d[4] for d in DRAWERS],
            metadatas=[{"wing": "agent", "room": d[1], "hall": "decisions", "corridor": d[2],
                        "filed_at": d[3], "lifecycle_status": "active"} for d in DRAWERS])
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "SCARS.md").write_text(SCARS_MD, encoding="utf-8")
    trail = tmp_path / "memory" / "adjudicator"
    trail.mkdir(parents=True)
    rows = [{"ts": _utc(t), "kind": "scar_predicate", "scar_id": s, "name": "no private names",
             "denied": d, "would_deny": not d, "reason": f"scar {s} said no",
             "command": "git push origin main"} for s, t, d in FIRES]
    rows.append({"ts": _utc("2026-11-20T15:00:00"), "kind": "preflight", "tier": "red"})
    (trail / "2026-11-20.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    (tmp_path / "corridors.json").write_text(json.dumps(REGISTRY), encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_SCARS_FILE", str(tmp_path / "config" / "SCARS.md"))
    monkeypatch.setenv("MEMPALACE_PATH", str(path))
    from harness import compass, palace
    monkeypatch.setattr(palace, "_palace_path", lambda: str(path))
    monkeypatch.setattr(compass, "_registry_path", lambda: tmp_path / "corridors.json")
    return tmp_path


def _digest(root: Path) -> str:
    return hashlib.sha256((root / "palace" / "chroma.sqlite3").read_bytes()).hexdigest()


def _scar(out, sid):
    return next(s for s in out["scars"] if s["id"] == sid)


def test_a_scar_is_pinned_to_the_first_drawer_that_names_it_after_promotion(body):
    out = sm.scar_map(body)
    s4 = _scar(out, "S004")
    assert s4["place"]["id"] == "d1" and s4["place_how"] == "names_it"
    assert s4["place"]["room"] == "garden" and s4["place"]["corridor"] == "lighthouse"
    assert [d["id"] for d in s4["evidence"]] == ["d0", "d1"]          # the why, oldest first
    assert s4["standing"] is True and s4["corridor"] == "lighthouse"


def test_a_scar_no_drawer_names_falls_back_to_its_promotion_day(body):
    s7 = _scar(sm.scar_map(body), "S007")
    assert s7["place"]["id"] == "y1" and s7["place_how"] == "filed_that_day"
    assert s7["crossings"] == [] and s7["evidence"] == []


def test_crossings_are_grouped_by_day_and_heading_and_pinned_to_what_was_filed_before(body):
    out = sm.scar_map(body)
    xs = _scar(out, "S004")["crossings"]
    assert [(c["day"], c["corridor"], c["fires"]) for c in xs] == [
        ("2026-11-20", "orchard", 2), ("2026-11-25", "", 1), ("2026-11-28", "", 1)]
    assert xs[0]["denied"] == 1 and xs[0]["would_deny"] == 1
    assert xs[0]["place"]["id"] == "x1"               # filed at 14:00, before the 15:00 fire; not x2
    assert xs[1]["place"]["id"] == "x3"               # no heading open: any drawer that day
    assert xs[2]["place"] is None                     # nothing filed that day
    assert xs[0]["command"] == "git push origin main" and "S004" in xs[0]["reason"]
    assert out["fires_total"] == 5 and out["placed"] == 3 and out["unplaced"] == 1


def test_a_retired_scar_keeps_its_crossings(body):
    s2 = _scar(sm.scar_map(body), "S002")
    assert s2["standing"] is False and s2["text"] == "" and s2["place"] is None
    assert [c["day"] for c in s2["crossings"]] == ["2026-11-25"]


def test_corridor_at_reads_the_registry_windows():
    at = lambda local: _utc(local)  # noqa: E731
    assert sm.corridor_at(REGISTRY, at("2026-11-02T09:00:00")) == "lighthouse"
    assert sm.corridor_at(REGISTRY, at("2026-11-16T09:00:00")) == "orchard"
    assert sm.corridor_at(REGISTRY, at("2026-12-01T09:00:00")) == ""
    assert sm.corridor_at(REGISTRY + [{"opened_at": "nonsense"}], "not a time") == ""


def test_the_build_only_reads(body):
    before = _digest(body)
    sm.scar_map(body)
    assert _digest(body) == before


def test_no_palace_still_answers(tmp_path):
    out = sm.build(str(tmp_path / "nowhere"), scars.list_scars(), [], [])
    assert out["fires_total"] == 0
    assert all(s["place"] is None for s in out["scars"])


def test_route_answers_and_never_500s(body, monkeypatch):
    from flask import Flask
    from tower.scar_map_routes import register_scar_map
    app = Flask(__name__)
    register_scar_map(app, body)
    c = app.test_client()
    r = c.get("/api/palace/scars")
    assert r.status_code == 200 and _scar(r.get_json(), "S004")["place"]["id"] == "d1"
    monkeypatch.setattr(sm, "scar_map", lambda root: 1 / 0)
    r = c.get("/api/palace/scars")
    assert r.status_code == 200 and r.get_json()["scars"] == [] and "ZeroDivisionError" in r.get_json()["error"]
    assert c.post("/api/palace/scars").status_code == 405
