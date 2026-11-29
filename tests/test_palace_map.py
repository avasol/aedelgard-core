"""The palace as a map (harness/palace_map.py) and its Tower routes.

Runs against a REAL Chroma collection on disk (invented text, explicit
vectors — no embedding model is loaded), because the module's whole job is to
read Chroma's own SQLite schema and its vector index correctly."""
from __future__ import annotations

import hashlib
import math
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

chromadb = pytest.importorskip("chromadb")
np = pytest.importorskip("numpy")

from harness import palace_map as pm  # noqa: E402

HALLS = ["decisions", "projects", "people"]
ROOMS = {("agent", "garden"): 60, ("agent", "letters"): 5, ("wing_b", "diary"): 12}


@pytest.fixture(scope="module")
def palace(tmp_path_factory):
    root = tmp_path_factory.mktemp("palace_map")
    path = root / "palace"
    path.mkdir()
    rng = np.random.default_rng(3)
    centre = {h: rng.normal(size=16) * 3 for h in HALLS}
    client = chromadb.PersistentClient(path=str(path))
    col = client.get_or_create_collection("mempalace_drawers", metadata={"hnsw:space": "cosine"})
    for (wing, room), count in ROOMS.items():
        ids, embs, docs, metas = [], [], [], []
        for i in range(count):
            hall = HALLS[i % 3]
            ids.append(f"{room}-{i:03d}")
            embs.append((centre[hall] + rng.normal(size=16) * 0.3).tolist())
            docs.append(f"Note {i} about the {hall} of the {room}. The copper kettle is on the bench.")
            metas.append({"wing": wing, "room": room, "hall": hall, "lifecycle_status": "active",
                          "filed_at": f"2026-03-{1 + i % 27:02d}T08:00:00", "confidence": 1.0,
                          "source_file": f"/data/memory/2026-03-{1 + i % 27:02d}.md",
                          "entities": "Mira;Oskar" if i % 4 == 0 else "Mira"})
        metas[0]["lifecycle_status"] = "superseded"
        metas[0]["superseded_by"] = ids[1]
        col.add(ids=ids, embeddings=embs, documents=docs, metadatas=metas)
    kg = root / "knowledge_graph.sqlite3"
    with sqlite3.connect(kg) as db:
        db.execute("CREATE TABLE triples (id TEXT PRIMARY KEY, subject TEXT, predicate TEXT,"
                   " object TEXT, valid_from TEXT, valid_to TEXT)")
        db.executemany("INSERT INTO triples VALUES (?,?,?,?,?,?)", [
            ("t1", "mira", "tends", "garden", "2026-01-02", None),
            ("t2", "oskar", "built", "lamp_room", "2026-02-01", "2026-06-01"),
            ("t3", "mira", "prefers", "tea", "2026-03-01", None)])
    return {"path": str(path), "kg": str(kg), "col": col}


def _digest(path: str) -> str:
    return hashlib.sha256((Path(path) / "chroma.sqlite3").read_bytes()).hexdigest()


# ── the architecture ───────────────────────────────────────────────────────

def test_overview_counts_wings_rooms_halls(palace):
    o = pm.overview(palace["path"], palace["kg"])
    assert o["total"] == 77
    assert o["wings"] == [{"name": "agent", "count": 65}, {"name": "wing_b", "count": 12}]
    assert [(r["wing"], r["room"], r["count"]) for r in o["rooms"]] == [
        ("agent", "garden", 60), ("wing_b", "diary", 12), ("agent", "letters", 5)]
    assert o["rooms"][0]["halls"] == {"decisions": 20, "projects": 20, "people": 20}
    assert sum(h["count"] for h in o["halls"]) == 77


def test_overview_carries_the_knowledge_graph_current_and_ended(palace):
    kg = pm.overview(palace["path"], palace["kg"])["kg"]
    assert len(kg["triples"]) == 3 and kg["truncated"] is False
    ended = [t for t in kg["triples"] if t["to"]]
    assert ended == [{"s": "oskar", "p": "built", "o": "lamp_room",
                      "from": "2026-02-01", "to": "2026-06-01"}]


def test_missing_palace_and_missing_kg_are_empty_not_errors(tmp_path):
    o = pm.overview(str(tmp_path / "nowhere"), str(tmp_path / "no.sqlite3"))
    assert o["total"] == 0 and o["rooms"] == [] and o["kg"]["triples"] == []
    assert pm.room(str(tmp_path / "nowhere"), "a", "b")["drawers"] == []
    assert pm.drawer(str(tmp_path / "nowhere"), "x") is None
    assert pm.find(str(tmp_path / "nowhere"), "kettle") == []


# ── one room ───────────────────────────────────────────────────────────────

def test_room_places_drawers_by_their_vectors_inside_the_unit_ball(palace):
    r = pm.room(palace["path"], "agent", "garden", col=palace["col"])
    assert (r["count"], r["shown"], r["layout"]) == (60, 60, "vectors")
    assert all(math.sqrt(sum(v * v for v in d["p"])) <= 1.001 for d in r["drawers"])
    # near in the room == near in meaning: a hall's drawers sit closer to each
    # other than to another hall's
    by = {h: [d["p"] for d in r["drawers"] if d["hall"] == h] for h in HALLS}
    mean = {h: [sum(p[i] for p in ps) / len(ps) for i in range(3)] for h, ps in by.items()}
    spread = max(math.dist(p, mean[h]) for h, ps in by.items() for p in ps)
    apart = min(math.dist(mean[a], mean[b]) for a in HALLS for b in HALLS if a < b)
    assert spread < apart


def test_room_samples_evenly_across_the_whole_room(palace):
    r = pm.room(palace["path"], "agent", "garden", col=palace["col"], limit=10)
    assert (r["count"], r["shown"]) == (60, 10)
    assert [d["id"] for d in r["drawers"]] == [f"garden-{i:03d}" for i in range(0, 60, 6)]


def test_room_without_vectors_still_renders_and_says_so(palace):
    a = pm.room(palace["path"], "agent", "letters", col=None)
    b = pm.room(palace["path"], "agent", "letters", col=None)
    assert a["layout"] == "hall" and a["shown"] == 5
    assert [d["p"] for d in a["drawers"]] == [d["p"] for d in b["drawers"]]  # stable


def test_room_reports_lifecycle_and_supersession(palace):
    r = pm.room(palace["path"], "agent", "letters", col=palace["col"])
    first = r["drawers"][0]
    assert (first["status"], first["superseded_by"]) == ("superseded", "letters-001")
    assert first["date"] == "2026-03-01" and first["source"] == "2026-03-01.md"
    assert first["preview"].startswith("Note 0 about the decisions")


# ── one drawer, and the way onward ─────────────────────────────────────────

def test_drawer_returns_text_metadata_and_nearest_vectors(palace):
    d = pm.drawer(palace["path"], "garden-004", col=palace["col"], k=5)
    assert (d["wing"], d["room"], d["hall"]) == ("agent", "garden", "projects")
    assert d["text"].startswith("Note 4 about the projects of the garden")
    assert d["entities"] == ["Mira", "Oskar"]
    ns = d["neighbours"]
    assert len(ns) == 5 and "garden-004" not in [n["id"] for n in ns]
    assert [n["distance"] for n in ns] == sorted(n["distance"] for n in ns)
    assert {n["hall"] for n in ns} == {"projects"}       # its own kind lies nearest
    assert all(n["wing"] and n["room"] for n in ns)      # enough to fly there


def test_unknown_drawer_is_none(palace):
    assert pm.drawer(palace["path"], "no-such-drawer", col=palace["col"]) is None


def test_drawer_without_an_index_has_no_neighbours(palace):
    d = pm.drawer(palace["path"], "garden-004", col=None)
    assert d["text"] and d["neighbours"] == []


def test_find_is_lexical_and_scoped_to_drawers(palace):
    hits = pm.find(palace["path"], "copper kettle garden", limit=5)
    assert len(hits) == 5 and all(h["room"] == "garden" for h in hits)
    assert pm.find(palace["path"], "zeppelin") == []
    assert pm.find(palace["path"], "a b") == []           # nothing a trigram index can match


def test_the_sqlite_paths_never_write(palace):
    before = _digest(palace["path"])
    pm.overview(palace["path"], palace["kg"])
    pm.room(palace["path"], "agent", "garden", col=None)
    pm.drawer(palace["path"], "garden-004", col=None)
    pm.find(palace["path"], "copper kettle")
    assert _digest(palace["path"]) == before


# ── the Tower routes ───────────────────────────────────────────────────────

@pytest.fixture
def client(palace, monkeypatch):
    from harness import palace as hp
    from tower.app import create_tower
    monkeypatch.setenv("MEMPALACE_PATH", palace["path"])
    monkeypatch.setattr(hp, "_drawers_collection", lambda: palace["col"])
    return create_tower(agent=None, scheduler=None).test_client()


def test_routes_serve_the_map(client):
    assert client.get("/api/palace/map").get_json()["total"] == 77
    room = client.get("/api/palace/room?wing=agent&room=garden").get_json()
    assert room["layout"] == "vectors" and room["shown"] == 60
    d = client.get("/api/palace/drawer?id=garden-004").get_json()
    assert d["neighbours"] and d["room"] == "garden"
    assert len(client.get("/api/palace/find?q=copper+kettle").get_json()) > 0


def test_routes_refuse_bad_requests_and_writes(client):
    assert client.get("/api/palace/room").status_code == 400
    assert client.get("/api/palace/drawer").status_code == 400
    assert client.get("/api/palace/drawer?id=nope").status_code == 404
    for path in ("/api/palace/map", "/api/palace/room", "/api/palace/drawer", "/api/palace/find"):
        assert client.post(path).status_code == 405, path


def test_page_wears_the_uniform_cloth_and_stays_offline(client):
    html = client.get("/palace").get_data(as_text=True)
    assert "/static/aedelgard-uniform.css" in html and "ae-uniform-nav" not in html
    assert 'class="ae-back pl-back" href="/chat"' in html              # its own way back, hidden when framed
    assert "/static/palace-3d.js" in html
    js = (ROOT / "tower/static/palace-3d.js").read_text(encoding="utf-8")
    for remote in ("http://", "https://", "//cdn"):
        assert remote not in html and remote not in js, f"the palace must not fetch {remote}"
    nav = (ROOT / "tower/static/aedelgard-nav.js").read_text(encoding="utf-8")
    assert "/palace?embed=1" in nav                                    # the shell frames it in place


def test_locate_places_drawers_by_id_and_skips_unknown(palace):
    got = pm.locate(palace["path"], ["letters-002", "nope", "garden-004", "letters-002"])
    assert [(d["id"], d["wing"], d["room"], d["hall"]) for d in got] == [
        ("letters-002", "agent", "letters", "people"), ("garden-004", "agent", "garden", "projects")]
    assert pm.locate(palace["path"], []) == []


def test_locate_route_and_plugin_discovery(client, tmp_path, monkeypatch):
    got = client.get("/api/palace/locate?ids=garden-004,nope").get_json()
    assert [d["id"] for d in got] == ["garden-004"]
    assert client.post("/api/palace/locate").status_code == 405
    # a palace-<name>.js dropped into static is loaded by the page, after the core
    static = tmp_path / "static"
    static.mkdir()
    for name in ("palace-3d.js", "palace-zeta.js", "palace-alpha.js", "other.js"):
        (static / name).write_text("", encoding="utf-8")
    monkeypatch.setattr(client.application, "static_folder", str(static))
    html = client.get("/palace").get_data(as_text=True)
    order = [html.index(f"/static/{n}") for n in ("palace-3d.js", "palace-alpha.js", "palace-zeta.js")]
    assert order == sorted(order) and "other.js" not in html
    assert html.count("/static/palace-3d.js") == 1


def test_origin_count_counts_and_unknown_is_not_zero(palace, tmp_path):
    assert pm.origin_count(palace["path"], "correction") == 0
    assert pm.origin_count(str(tmp_path / "nowhere"), "correction") is None
