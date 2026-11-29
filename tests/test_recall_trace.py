"""PROTECTED — job recall-ledger-1 (docs/SPEC_palace_convoy.md §1).

The recall ledger: which drawers the mind recalled, per turn. Ids and places
only — never a drawer's text."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HITS = [
    {"id": "d1", "wing": "agent", "room": "garden", "hall": "projects", "distance": 0.21},
    {"id": "d2", "wing": "agent", "room": "letters", "hall": "people", "distance": None},
]


def _ledger(tmp_path):
    from harness.recall_trace import RecallLedger
    return RecallLedger(tmp_path)


# ── the ledger ─────────────────────────────────────────────────────────────

def test_record_and_read_turn_in_order(tmp_path):
    led = _ledger(tmp_path)
    first = led.record(turn="t1", channel="tower", query="where is the kettle", hits=HITS)
    led.record(turn="t2", channel="tower", query="other", hits=HITS[:1])
    led.record(turn="t1", channel="tower", query="second look", hits=HITS[:1])
    got = led.read_turn("t1")
    assert [g["seq"] for g in got] == [1, 2]
    assert got[0] == first
    assert got[0]["hits"] == HITS and got[0]["query"] == "where is the kettle"
    assert got[0]["channel"] == "tower" and got[0]["turn"] == "t1" and "T" in got[0]["ts"]
    assert led.read_turn("nope") == []
    files = list((tmp_path / "recall").glob("*.jsonl"))
    assert len(files) == 1 and files[0].stem == got[0]["ts"][:10]


def test_keeps_ids_and_places_never_text(tmp_path):
    led = _ledger(tmp_path)
    noisy = [dict(HITS[0], text="SECRET BODY", content="SECRET BODY", preview="SECRET", source_file="/x.md")]
    led.record(turn="t1", channel="tower", query="q" * 500, hits=noisy * 30)
    item = led.read_turn("t1")[0]
    assert len(item["hits"]) == 20                          # capped
    assert set(item["hits"][0]) == {"id", "wing", "room", "hall", "distance"}
    assert item["query"] == "q" * 200                       # a head, not the whole prompt
    raw = (tmp_path / "recall").glob("*.jsonl").__next__().read_text(encoding="utf-8")
    assert "SECRET" not in raw


def test_bad_input_never_raises_and_hits_without_an_id_are_dropped(tmp_path):
    led = _ledger(tmp_path)
    led.record(turn="t1", channel="tower", query=None, hits=None)
    led.record(turn="t1", channel="tower", query="q", hits=[{"wing": "agent"}, "junk", HITS[0]])
    a, b = led.read_turn("t1")
    assert a["hits"] == [] and a["query"] == ""
    assert b["hits"] == [HITS[0]]


def test_recent_is_one_channel_newest_first_and_bounded(tmp_path):
    led = _ledger(tmp_path)
    for i in range(4):
        led.record(turn=f"r{i}", channel="reflection", query="", hits=HITS[:1])
        led.record(turn=f"t{i}", channel="tower", query="", hits=HITS[:1])
    got = led.recent("reflection", days=7, limit=3)
    assert [g["turn"] for g in got] == ["r3", "r2", "r1"]
    assert led.recent("nobody") == []


def test_torn_line_is_skipped_and_missing_dir_is_empty(tmp_path):
    led = _ledger(tmp_path)
    led.record(turn="t1", channel="tower", query="q", hits=HITS)
    f = next((tmp_path / "recall").glob("*.jsonl"))
    f.write_text(f.read_text(encoding="utf-8") + '{"turn": "t1", "seq": 9, "hi', encoding="utf-8")
    assert [g["seq"] for g in led.read_turn("t1")] == [1]
    from harness.recall_trace import RecallLedger
    assert RecallLedger(tmp_path / "fresh").read_turn("t1") == []


# ── palace.search reports what it found ────────────────────────────────────

pytest.importorskip("mempalace")
from harness import palace  # noqa: E402

RESULTS = [
    {"drawer_id": "d1", "wing": "agent", "room": "garden", "hall": "projects", "distance": 0.21,
     "text": "The kettle is on the bench."},
    {"drawer_id": "d2", "wing": "agent", "room": "letters", "hall": "people", "content": "A letter."},
]


@pytest.fixture
def plain(tmp_path, monkeypatch):
    store = tmp_path / "palace"
    store.mkdir()
    import mempalace.searcher as searcher
    state = {"results": RESULTS}
    monkeypatch.setattr(palace, "_palace_path", lambda: str(store))
    monkeypatch.setattr(palace, "_journal_fallback", lambda *a, **k: "")
    monkeypatch.setattr(palace, "_drop_inactive", lambda drawers: drawers)
    monkeypatch.setattr(searcher, "search_memories", lambda **kw: {"results": state["results"]})
    return state


def test_search_hands_its_hits_to_on_hits_once(plain):
    got = []
    out = palace.search("kettle", on_hits=got.append)
    assert got == [HITS]
    assert out == palace.search("kettle")                   # the tool result is unchanged


def test_on_hits_is_not_called_for_a_miss_and_may_fail_safely(plain):
    def boom(hits):
        raise RuntimeError("ledger down")
    assert palace.search("kettle", on_hits=boom) == palace.search("kettle")
    plain["results"] = []
    got = []
    palace.search("kettle", on_hits=got.append)
    assert got == []


def test_scoped_search_reports_ids_and_drops_what_recall_drops(tmp_path, monkeypatch):
    store = tmp_path / "palace"
    store.mkdir()
    from mempalace.backends import chroma
    monkeypatch.setattr(palace, "_palace_path", lambda: str(store))
    monkeypatch.setattr(palace, "_journal_fallback", lambda *a, **k: "")
    monkeypatch.setattr(chroma, "hnsw_capacity_status", lambda *a, **k: {"status": "ok", "diverged": False})
    monkeypatch.setattr(palace, "query_collection_with_orphan_heal", lambda *a, **k: {
        "ids": [["s1", "s2"]], "documents": [["Alpha.", "Beta."]], "distances": [[0.1, 0.2]],
        "metadatas": [[{"wing": "agent", "room": "garden", "hall": "projects", "lifecycle_status": "active"},
                       {"wing": "agent", "room": "garden", "hall": "projects", "lifecycle_status": "retired"}]]})
    got = []
    palace.search("alpha", hall="projects", on_hits=got.append)
    assert got == [[{"id": "s1", "wing": "agent", "room": "garden", "hall": "projects", "distance": 0.1}]]
