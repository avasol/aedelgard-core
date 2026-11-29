"""The person's hand on a recalled memory (tower/recall_routes.py).

A reply shows the memories it drew on; these routes let the person read one in
full and correct it from the conversation:

    GET  /api/recall/drawer?id=      one memory, in full, read-only
    POST /api/recall/retire          {"id", "reason"}   set it aside
    POST /api/recall/update          {"id", "content"}  replace what it says

Runs against a REAL Chroma collection on disk (invented text, explicit vectors,
no embedding model), like tests/test_palace_map.py: retiring must change what
the palace itself reports.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

chromadb = pytest.importorskip("chromadb")

from harness import palace as hp  # noqa: E402

HEADER = "X-Aedelgard-Approval-Token"
KETTLE = "garden-000"
LAMP = "garden-001"


@pytest.fixture()
def world(tmp_path, monkeypatch):
    path = tmp_path / "palace"
    path.mkdir()
    client = chromadb.PersistentClient(path=str(path))
    col = client.get_or_create_collection("mempalace_drawers", metadata={"hnsw:space": "cosine"})
    col.add(
        ids=[KETTLE, LAMP],
        embeddings=[[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        documents=["The copper kettle lives on the bench.\n\nIt was a gift from Mira.",
                   "The lamp room is on the second floor."],
        metadatas=[
            {"wing": "agent", "room": "garden", "hall": "decisions", "lifecycle_status": "active",
             "filed_at": "2026-03-04T08:00:00", "confidence": 0.8, "origin": "conversation",
             "source_file": "/data/memory/2026-03-04.md"},
            {"wing": "agent", "room": "garden", "hall": "projects", "lifecycle_status": "active",
             "filed_at": "2026-03-05T08:00:00", "confidence": 1.0,
             "source_file": "/data/memory/2026-03-05.md"},
        ],
    )
    from tower.app import create_tower
    monkeypatch.setenv("MEMPALACE_PATH", str(path))
    monkeypatch.setattr(hp, "_drawers_collection", lambda: col)
    app = create_tower(agent=None, scheduler=None)
    return {"client": app.test_client(), "col": col,
            "token": {HEADER: app.config["APPROVAL_TOKEN"]}}


def _status(col, did):
    return col.get(ids=[did], include=["metadatas"])["metadatas"][0]


# ── which replies drew on memory ─────────────────────────────────────────────

def test_summary_lists_each_turns_drawers_once_in_recall_order(tmp_path):
    from types import SimpleNamespace

    from flask import Flask

    from harness.recall_trace import RecallLedger
    from tower.recall_routes import register_recall

    ledger = RecallLedger(tmp_path)
    ledger.record(turn="t1", channel="tower", query="kettle", hits=[{"id": "a"}, {"id": "b"}])
    ledger.record(turn="t1", channel="tower", query="bench", hits=[{"id": "b"}, {"id": "c"}])
    ledger.record(turn="t2", channel="tower", query="nothing found", hits=[])
    ledger.record(turn="t3", channel="discord", query="elsewhere", hits=[{"id": "z"}])
    app = Flask(__name__)
    register_recall(app, SimpleNamespace(recall=ledger), None)
    c = app.test_client()
    # ids only, per turn, de-duplicated, in the order they were recalled; a turn
    # that recalled nothing is absent; another channel's turns are not this chat's
    assert c.get("/api/recall/summary").get_json() == {"turns": {"t1": ["a", "b", "c"]}}
    assert c.get("/api/recall/summary?channel=discord").get_json() == {"turns": {"t3": ["z"]}}


def test_summary_is_empty_without_an_agent(world):
    assert world["client"].get("/api/recall/summary").get_json() == {"turns": {}}


# ── reading one memory ───────────────────────────────────────────────────────

def test_drawer_returns_the_memory_in_full_without_neighbours(world):
    r = world["client"].get(f"/api/recall/drawer?id={KETTLE}")
    assert r.status_code == 200
    d = r.get_json()
    assert d["id"] == KETTLE
    assert d["text"] == "The copper kettle lives on the bench.\n\nIt was a gift from Mira."
    assert (d["wing"], d["room"], d["hall"]) == ("agent", "garden", "decisions")
    assert d["status"] == "active" and d["date"] == "2026-03-04"
    assert d["confidence"] == 0.8 and d["origin"] == "conversation"
    # the chip card needs the words, not the vector neighbourhood
    assert "neighbours" not in d and "entities" not in d


def test_drawer_unknown_or_missing_id(world):
    assert world["client"].get("/api/recall/drawer?id=nope").status_code == 404
    assert world["client"].get("/api/recall/drawer").status_code == 400


# ── setting one aside ────────────────────────────────────────────────────────

def test_retire_marks_the_drawer_historical_and_keeps_the_reason(world):
    r = world["client"].post("/api/recall/retire", headers=world["token"],
                             json={"id": KETTLE, "reason": "the kettle was sold"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json() == {"ok": True, "id": KETTLE, "status": "historical"}
    meta = _status(world["col"], KETTLE)
    assert meta["lifecycle_status"] == "historical"
    assert meta["retired_reason"].startswith("the kettle was sold")
    assert "by the person, in the conversation" in meta["retired_reason"]
    # the other memory is untouched, and the retired one still reads (audit)
    assert _status(world["col"], LAMP)["lifecycle_status"] == "active"
    assert world["client"].get(f"/api/recall/drawer?id={KETTLE}").get_json()["status"] == "historical"


def test_retire_needs_a_reason_and_a_real_drawer(world):
    c, tok = world["client"], world["token"]
    assert c.post("/api/recall/retire", headers=tok, json={"id": KETTLE, "reason": " "}).status_code == 400
    assert c.post("/api/recall/retire", headers=tok, json={"reason": "why"}).status_code == 400
    assert c.post("/api/recall/retire", headers=tok, json={"id": "nope", "reason": "why"}).status_code == 404
    assert _status(world["col"], KETTLE)["lifecycle_status"] == "active"


def test_retire_is_refused_without_the_chat_pages_token(world):
    """Changing what the mind remembers is the person's act: the same guard as
    an approval verdict (this machine, same origin, the per-boot token)."""
    c = world["client"]
    body = {"id": KETTLE, "reason": "the kettle was sold"}
    assert c.post("/api/recall/retire", json=body).status_code == 403
    assert c.post("/api/recall/retire", json=body, headers={HEADER: "wrong"}).status_code == 403
    cross = dict(world["token"], **{"Sec-Fetch-Site": "cross-site"})
    assert c.post("/api/recall/retire", json=body, headers=cross).status_code == 403
    assert c.post("/api/recall/update", json={"id": KETTLE, "content": "new words"}).status_code == 403
    assert _status(world["col"], KETTLE)["lifecycle_status"] == "active"


# ── replacing what one says ──────────────────────────────────────────────────

def test_update_files_the_correction_in_the_same_room_and_supersedes_the_old(world, monkeypatch):
    seen = {}

    async def fake_add(content, topic=None, wing=None, room=None, origin=None, confidence=None, **kw):
        seen.update(content=content, wing=wing, room=room, origin=origin)
        return "Filed to palace: agent/garden"
    monkeypatch.setattr(hp, "add_drawer", fake_add)
    r = world["client"].post("/api/recall/update", headers=world["token"],
                             json={"id": KETTLE, "content": "The copper kettle now lives in the pantry."})
    assert r.status_code == 200, r.get_json()
    assert r.get_json() == {"ok": True, "id": KETTLE, "status": "superseded"}
    assert seen == {"content": "The copper kettle now lives in the pantry.",
                    "wing": "agent", "room": "garden", "origin": "correction"}
    assert _status(world["col"], KETTLE)["lifecycle_status"] == "superseded"


def test_update_leaves_the_old_memory_active_when_the_correction_is_not_filed(world, monkeypatch):
    async def refused(content, **kw):
        return "[palace] refused: nothing to file"
    monkeypatch.setattr(hp, "add_drawer", refused)
    r = world["client"].post("/api/recall/update", headers=world["token"],
                             json={"id": KETTLE, "content": "Something else entirely."})
    assert r.status_code == 409
    assert "error" in r.get_json()
    assert _status(world["col"], KETTLE)["lifecycle_status"] == "active"


def test_update_needs_content_and_a_real_drawer(world, monkeypatch):
    async def never(content, **kw):
        raise AssertionError("nothing may be filed for a bad request")
    monkeypatch.setattr(hp, "add_drawer", never)
    c, tok = world["client"], world["token"]
    assert c.post("/api/recall/update", headers=tok, json={"id": KETTLE, "content": ""}).status_code == 400
    assert c.post("/api/recall/update", headers=tok, json={"content": "words"}).status_code == 400
    assert c.post("/api/recall/update", headers=tok, json={"id": "nope", "content": "words"}).status_code == 404
