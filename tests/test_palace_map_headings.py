"""PROTECTED — job palace-map-2 (docs/SPEC_palace_convoy.md §5).

Two more read-only shapes for the palace map: the headings (compass corridors)
drawers were filed under, and the palace's history month by month."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

chromadb = pytest.importorskip("chromadb")

from harness import palace_map as pm  # noqa: E402

# (id, wing, room, corridor, filed_at, content_date)
ROWS = [
    ("a1", "agent", "garden", "lighthouse", "2026-01-05T09:00:00", None),
    ("a2", "agent", "garden", "lighthouse", "2026-03-20T09:00:00", "2026-02-11"),   # content_date wins
    ("a3", "agent", "letters", "lighthouse", "2026-03-02T09:00:00", None),
    ("a4", "agent", "garden", "orchard", "2026-03-09T09:00:00", None),
    ("a5", "agent", "garden", None, "2026-01-20T09:00:00", None),                   # filed under no heading
    ("a6", "wing_b", "diary", None, "2026-04-01T09:00:00", None),
]


@pytest.fixture(scope="module")
def palace(tmp_path_factory):
    path = tmp_path_factory.mktemp("headings") / "palace"
    path.mkdir()
    col = chromadb.PersistentClient(path=str(path)).get_or_create_collection("mempalace_drawers")
    metas = []
    for did, wing, room, corridor, filed, content in ROWS:
        m = {"wing": wing, "room": room, "hall": "projects", "lifecycle_status": "active", "filed_at": filed}
        if corridor:
            m["corridor"] = corridor
        if content:
            m["content_date"] = content
        metas.append(m)
    col.add(ids=[r[0] for r in ROWS], embeddings=[[float(i), 1.0, 0.0] for i in range(len(ROWS))],
            documents=[f"Text of {r[0]}." for r in ROWS], metadatas=metas)
    return str(path)


def test_corridors_lists_each_heading_with_its_span_and_rooms(palace):
    assert pm.corridors(palace) == [
        {"name": "lighthouse", "count": 3, "first": "2026-01-05", "last": "2026-03-02",
         "rooms": [{"wing": "agent", "room": "garden", "count": 2}, {"wing": "agent", "room": "letters", "count": 1}]},
        {"name": "orchard", "count": 1, "first": "2026-03-09", "last": "2026-03-09",
         "rooms": [{"wing": "agent", "room": "garden", "count": 1}]},
    ]


def test_corridor_returns_its_drawers_in_the_order_they_happened(palace):
    c = pm.corridor(palace, "lighthouse")
    assert (c["name"], c["count"], c["shown"]) == ("lighthouse", 3, 3)
    assert [(d["id"], d["date"], d["wing"], d["room"]) for d in c["drawers"]] == [
        ("a1", "2026-01-05", "agent", "garden"), ("a2", "2026-02-11", "agent", "garden"),
        ("a3", "2026-03-02", "agent", "letters")]
    assert {"hall", "status", "preview", "corridor"} <= set(c["drawers"][0])
    assert c["drawers"][0]["corridor"] == "lighthouse"


def test_corridor_samples_evenly_and_unknown_is_empty(palace):
    c = pm.corridor(palace, "lighthouse", limit=2)
    assert (c["count"], c["shown"]) == (3, 2) and [d["id"] for d in c["drawers"]] == ["a1", "a2"]
    assert pm.corridor(palace, "nowhere") == {"name": "nowhere", "count": 0, "shown": 0, "drawers": []}


def test_timeline_counts_each_room_month_by_month(palace):
    t = pm.timeline(palace)
    assert t["months"] == ["2026-01", "2026-02", "2026-03", "2026-04"]      # every month in the span
    assert t["rooms"] == [
        {"wing": "agent", "room": "garden", "counts": [2, 1, 1, 0]},
        {"wing": "agent", "room": "letters", "counts": [0, 0, 1, 0]},
        {"wing": "wing_b", "room": "diary", "counts": [0, 0, 0, 1]},
    ]


def test_missing_palace_is_empty_and_nothing_is_written(palace, tmp_path):
    nowhere = str(tmp_path / "nowhere")
    assert pm.corridors(nowhere) == [] and pm.timeline(nowhere) == {"months": [], "rooms": []}
    assert pm.corridor(nowhere, "x")["drawers"] == []
    digest = lambda: hashlib.sha256((Path(palace) / "chroma.sqlite3").read_bytes()).hexdigest()
    before = digest()
    pm.corridors(palace); pm.corridor(palace, "lighthouse"); pm.timeline(palace)
    assert digest() == before


def test_routes(palace, monkeypatch):
    from tower.app import create_tower
    monkeypatch.setenv("MEMPALACE_PATH", palace)
    client = create_tower(agent=None, scheduler=None).test_client()
    assert [c["name"] for c in client.get("/api/palace/corridors").get_json()] == ["lighthouse", "orchard"]
    assert client.get("/api/palace/corridor?name=orchard").get_json()["count"] == 1
    assert client.get("/api/palace/corridor").status_code == 400
    assert client.get("/api/palace/timeline").get_json()["months"][0] == "2026-01"
    for path in ("/api/palace/corridors", "/api/palace/corridor?name=x", "/api/palace/timeline"):
        assert client.post(path).status_code == 405, path
