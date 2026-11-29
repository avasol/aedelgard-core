"""Acceptance tests for topic-filtered queue_pending, sync_threshold & HNSW WAL flush."""
from __future__ import annotations

import inspect
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import palace_hnsw_guard as guard  # noqa: E402


def _make_multi_collection_db(
    db_path: Path,
    *,
    drawers_vec_seq: int = 100,
    drawers_queue_seqs: list[int],
    closets_queue_seqs: list[int],
    sync_threshold: int | None = None,
) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE collections (id TEXT PRIMARY KEY, name TEXT NOT NULL);")
    conn.execute(
        "CREATE TABLE segments (id TEXT PRIMARY KEY, type TEXT, scope TEXT, collection TEXT);"
    )
    conn.execute("CREATE TABLE max_seq_id (segment_id TEXT PRIMARY KEY, seq_id INTEGER);")
    conn.execute(
        "CREATE TABLE embeddings_queue ("
        "seq_id INTEGER PRIMARY KEY, operation INTEGER, topic TEXT, id TEXT, vector BLOB);"
    )
    drawers_col = "03fc737d-f417-47d2-bc7e-6153233764e6"
    closets_col = "aaa3f0a0-9d6a-4a73-848e-dcdef1326ece"
    conn.execute("INSERT INTO collections VALUES (?, ?)", (drawers_col, "mempalace_drawers"))
    conn.execute("INSERT INTO collections VALUES (?, ?)", (closets_col, "mempalace_closets"))
    if sync_threshold is not None:
        conn.execute(
            "CREATE TABLE collection_metadata ("
            "collection_id TEXT, key TEXT, str_value TEXT, int_value INTEGER, float_value REAL, bool_value INTEGER);"
        )
        conn.execute(
            "INSERT INTO collection_metadata VALUES (?, 'hnsw:sync_threshold', NULL, ?, NULL, NULL)",
            (drawers_col, int(sync_threshold)),
        )
    conn.execute(
        "INSERT INTO segments VALUES (?, 'hnsw', 'VECTOR', ?)", ("vec-drawers", drawers_col)
    )
    conn.execute(
        "INSERT INTO segments VALUES (?, 'sqlite', 'METADATA', ?)", ("meta-drawers", drawers_col)
    )
    conn.execute(
        "INSERT INTO segments VALUES (?, 'hnsw', 'VECTOR', ?)", ("vec-closets", closets_col)
    )
    conn.execute("INSERT INTO max_seq_id VALUES (?, ?)", ("vec-drawers", drawers_vec_seq))
    conn.execute("INSERT INTO max_seq_id VALUES (?, ?)", ("vec-closets", 10))
    for seq in drawers_queue_seqs:
        conn.execute(
            "INSERT INTO embeddings_queue VALUES (?, 0, ?, ?, NULL)",
            (seq, f"persistent://default/default/{drawers_col}", f"d_{seq}"),
        )
    for seq in closets_queue_seqs:
        conn.execute(
            "INSERT INTO embeddings_queue VALUES (?, 0, ?, ?, NULL)",
            (seq, f"persistent://default/default/{closets_col}", f"c_{seq}"),
        )
    conn.commit()
    conn.close()


class _StrictChromaCollection:
    """Faithful minimal double of mempalace.backends.chroma.ChromaCollection.

    Exposes keyword-only `get()` and `upsert()`, and deliberately omits `peek()`
    (which does not exist on MemPalace's ChromaCollection).
    """

    def __init__(self, db_path: Path, target_seq: int) -> None:
        self._db_path = db_path
        self._target_seq = target_seq
        self.get_calls: list[dict] = []
        self.upsert_calls: list[dict] = []

    def get(
        self,
        *,
        ids=None,
        where=None,
        where_document=None,
        limit=None,
        offset=None,
        include=None,
    ):
        self.get_calls.append({"limit": limit, "include": include})
        return {
            "ids": ["drawer_1"],
            "documents": ["sample body"],
            "metadatas": [{"wing": "agent"}],
        }

    def upsert(self, *, documents, ids, metadatas=None, embeddings=None):
        self.upsert_calls.append({"ids": ids, "documents": documents, "metadatas": metadatas})
        conn = sqlite3.connect(str(self._db_path))
        conn.execute(
            "UPDATE max_seq_id SET seq_id = ? WHERE segment_id = 'vec-drawers'",
            (self._target_seq,),
        )
        conn.commit()
        conn.close()


def test_real_mempalace_chroma_collection_api_contract():
    """S005/S006 guard: verify MemPalace's ChromaCollection exposes get/upsert (no peek)."""
    from mempalace.backends.chroma import ChromaCollection

    assert hasattr(ChromaCollection, "get")
    assert hasattr(ChromaCollection, "upsert")
    assert not hasattr(ChromaCollection, "peek")
    get_sig = inspect.signature(ChromaCollection.get)
    assert "limit" in get_sig.parameters
    assert "include" in get_sig.parameters


def test_queue_pending_filters_to_mempalace_drawers_topic(tmp_path):
    db_path = tmp_path / "chroma.sqlite3"
    _make_multi_collection_db(
        db_path,
        drawers_vec_seq=100,
        drawers_queue_seqs=[99, 100, 101, 102],          # only 2 unflushed drawer rows
        closets_queue_seqs=[103, 104, 105, 106, 107],    # 5 closet rows must NOT inflate drawers
    )
    ro = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in ro.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert guard.read_palace_queue_pending(ro, tables, str(db_path)) == 2
    finally:
        ro.close()


def test_read_palace_sync_threshold_reads_collection_metadata_or_defaults(tmp_path):
    db_path = tmp_path / "chroma.sqlite3"
    _make_multi_collection_db(
        db_path,
        drawers_vec_seq=100,
        drawers_queue_seqs=[101],
        closets_queue_seqs=[],
        sync_threshold=50000,
    )
    ro = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in ro.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert guard.read_palace_sync_threshold(ro, tables) == 50000
    finally:
        ro.close()

    # Fallback to default 1000 when collection_metadata table is absent
    db_default = tmp_path / "default.sqlite3"
    _make_multi_collection_db(
        db_default,
        drawers_vec_seq=100,
        drawers_queue_seqs=[101],
        closets_queue_seqs=[],
        sync_threshold=None,
    )
    ro2 = sqlite3.connect(f"file:{db_default}?mode=ro", uri=True)
    try:
        tables2 = {r[0] for r in ro2.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert guard.read_palace_sync_threshold(ro2, tables2) == 1000
    finally:
        ro2.close()


def test_flush_palace_hnsw_skips_when_below_collection_sync_threshold(tmp_path, monkeypatch):
    db_path = tmp_path / "chroma.sqlite3"
    _make_multi_collection_db(
        db_path,
        drawers_vec_seq=100,
        drawers_queue_seqs=list(range(101, 106)),  # 5 unflushed < sync_threshold 50000
        closets_queue_seqs=[],
        sync_threshold=50000,
    )
    called = []
    monkeypatch.setattr(guard, "_open_chroma_collection", lambda *a, **kw: called.append(a))
    res = guard.flush_palace_hnsw_if_needed(str(tmp_path))
    assert res["flushed"] is False
    assert res["before"] == 5
    assert res["after"] == 5
    assert res.get("threshold") == 50000
    assert res.get("reason") == "below_threshold"
    assert called == []


def test_flush_palace_hnsw_reupserts_via_get_not_peek_when_over_threshold(tmp_path, monkeypatch):
    db_path = tmp_path / "chroma.sqlite3"
    _make_multi_collection_db(
        db_path,
        drawers_vec_seq=100,
        drawers_queue_seqs=list(range(101, 106)),  # 5 unflushed > threshold=3
        closets_queue_seqs=[],
    )

    strict_col = _StrictChromaCollection(db_path, target_seq=105)
    monkeypatch.setattr(guard, "_open_chroma_collection", lambda *a, **kw: strict_col)

    res = guard.flush_palace_hnsw_if_needed(str(tmp_path), threshold=3)
    assert len(strict_col.get_calls) == 1
    assert strict_col.get_calls[0]["limit"] == 1
    assert len(strict_col.upsert_calls) == 1
    assert res["before"] == 5
    assert res["after"] == 0
    assert res["flushed"] is True


def test_flush_palace_hnsw_never_raises_on_error(tmp_path, monkeypatch):
    db_path = tmp_path / "chroma.sqlite3"
    _make_multi_collection_db(
        db_path,
        drawers_vec_seq=100,
        drawers_queue_seqs=list(range(101, 106)),
        closets_queue_seqs=[],
    )
    monkeypatch.setattr(
        guard,
        "_open_chroma_collection",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("locked")),
    )
    res = guard.flush_palace_hnsw_if_needed(str(tmp_path), threshold=2)
    assert res["flushed"] is False
    assert "locked" in res.get("error", "")


def test_palace_stats_respects_collection_sync_threshold_for_queue_warn(tmp_path, monkeypatch):
    """Collections with hnsw:sync_threshold=50000 must not raise queue_warn at 1,500 queued."""
    import tower.app as tower_app

    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    db_path = palace_dir / "chroma.sqlite3"
    _make_multi_collection_db(
        db_path,
        drawers_vec_seq=100,
        drawers_queue_seqs=list(range(101, 1601)),  # 1,500 queued (>1000, <50000)
        closets_queue_seqs=[],
        sync_threshold=50000,
    )
    monkeypatch.setenv("MEMPALACE_PATH", str(palace_dir))
    app = tower_app.create_tower(agent=None, scheduler=None)
    client = app.test_client()
    resp = client.get("/api/palace-stats")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["queue_pending"] == 1500
    assert data["queue_sync_threshold"] == 50000
    assert data["queue_warn"] is False
