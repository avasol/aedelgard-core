"""Tests for HNSW unindexed-orphan detection, self-healing, and boot/readiness probing.

Covers the quiet-hours finding where `hnsw_capacity_status` reported `status='ok'`
(`148,018 / 148,260`, within the 2,000 flush-lag threshold) and `quarantine_stale_hnsw`
logged "flush-lag, not corruption. Leaving in place", yet 208 drawers were absent from
BOTH `index_metadata.pickle` (`id_to_label`) and the replayable `embeddings_queue`
(`seq_id > vec_max_seq AND vector IS NOT NULL`), causing filtered ChromaDB queries
(`where={'corridor': ...}`) to raise `InternalError: Error executing plan: Internal error: Error finding id`.
"""
from __future__ import annotations

import pickle
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _build_synthetic_palace(
    palace_dir: Path,
    *,
    pickle_ids: list[str],
    sqlite_rows: list[tuple[int, str, int, str, dict]],
    queue_rows: list[tuple[int, int, str, bytes | None]],
    vec_max_seq: int = 100,
) -> tuple[str, str]:
    """Create a synthetic ChromaDB SQLite + HNSW pickle layout for unit testing."""
    palace_dir.mkdir(parents=True, exist_ok=True)
    vec_seg = "f0dc3b50-884d-496e-a285-785f1ec0d52b"
    meta_seg = "0c9e54d3-8f82-497f-aed3-21b5b591a3a9"
    col_id = "03fc737d-f417-47d2-bc7e-6153233764e6"

    seg_dir = palace_dir / vec_seg
    seg_dir.mkdir(parents=True, exist_ok=True)
    id_to_label = {eid: idx + 1 for idx, eid in enumerate(pickle_ids)}
    label_to_id = {idx + 1: eid for idx, eid in enumerate(pickle_ids)}
    payload = {
        "dimensionality": 384,
        "total_elements_added": len(pickle_ids),
        "max_seq_id": None,
        "id_to_label": id_to_label,
        "label_to_id": label_to_id,
        "id_to_seq_id": {},
    }
    with open(seg_dir / "index_metadata.pickle", "wb") as f:
        pickle.dump(payload, f)
    (seg_dir / "data_level0.bin").write_bytes(b"\x00" * 4096)

    db_path = palace_dir / "chroma.sqlite3"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            """
            CREATE TABLE collections (id TEXT PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE segments (id TEXT PRIMARY KEY, type TEXT, scope TEXT, collection TEXT);
            CREATE TABLE max_seq_id (segment_id TEXT PRIMARY KEY, seq_id INTEGER);
            CREATE TABLE embeddings (
                id INTEGER PRIMARY KEY,
                segment_id TEXT NOT NULL,
                embedding_id TEXT NOT NULL,
                seq_id INTEGER NOT NULL
            );
            CREATE TABLE embedding_metadata (
                id INTEGER,
                key TEXT,
                string_value TEXT,
                int_value INTEGER,
                float_value REAL,
                bool_value INTEGER
            );
            CREATE TABLE embeddings_queue (
                seq_id INTEGER PRIMARY KEY,
                operation INTEGER NOT NULL,
                topic TEXT NOT NULL,
                id TEXT NOT NULL,
                vector BLOB,
                encoding TEXT,
                metadata TEXT
            );
            """
        )
        conn.execute("INSERT INTO collections VALUES (?, 'mempalace_drawers')", (col_id,))
        conn.execute(
            "INSERT INTO segments VALUES (?, 'urn:chroma:segment/vector/hnsw-local-persisted', 'VECTOR', ?)",
            (vec_seg, col_id),
        )
        conn.execute(
            "INSERT INTO segments VALUES (?, 'urn:chroma:segment/metadata/sqlite', 'METADATA', ?)",
            (meta_seg, col_id),
        )
        conn.execute("INSERT INTO max_seq_id VALUES (?, ?)", (vec_seg, vec_max_seq))
        for int_id, eid, seq_id, doc, meta in sqlite_rows:
            conn.execute(
                "INSERT INTO embeddings VALUES (?, ?, ?, ?)",
                (int_id, meta_seg, eid, seq_id),
            )
            conn.execute(
                "INSERT INTO embedding_metadata (id, key, string_value) VALUES (?, 'chroma:document', ?)",
                (int_id, doc),
            )
            for k, v in (meta or {}).items():
                conn.execute(
                    "INSERT INTO embedding_metadata (id, key, string_value) VALUES (?, ?, ?)",
                    (int_id, k, str(v)),
                )
        for q_seq, op, eid, vec in queue_rows:
            conn.execute(
                "INSERT INTO embeddings_queue VALUES (?, ?, 'topic', ?, ?, 'FLOAT32', '{}')",
                (q_seq, op, eid, vec),
            )
        conn.commit()
    finally:
        conn.close()
    return vec_seg, meta_seg


def test_find_unindexed_hnsw_orphans_distinguishes_replayable_queue_from_orphans(tmp_path):
    """Drawers missing from index_metadata.pickle are healthy flush-lag ONLY if they
    appear in embeddings_queue with seq_id > vec_max_seq and vector IS NOT NULL.
    Drawers absent from both pickle and replayable queue are unindexed orphans."""
    from harness import palace_hnsw_guard as guard

    _build_synthetic_palace(
        tmp_path,
        pickle_ids=["d_persisted_1", "d_persisted_2"],
        sqlite_rows=[
            (1, "d_persisted_1", 10, "doc 1", {"corridor": "next_ui"}),
            (2, "d_persisted_2", 20, "doc 2", {"corridor": "next_ui"}),
            # Orphan: seq_id=50 <= vec_max_seq=100, not in pickle, not in replayable queue
            (3, "d_orphan_1", 50, "orphan doc", {"corridor": "next_ui"}),
            # Normal flush-lag: seq_id=105 > vec_max_seq=100, has vector in queue
            (4, "d_flushlag_1", 105, "flushlag doc", {"corridor": "next_ui"}),
            # Metadata-only update (op=1, vector=None) on an unpersisted id is still an orphan
            (5, "d_meta_only_orphan", 106, "meta orphan", {"corridor": "next_ui"}),
        ],
        queue_rows=[
            (105, 0, "d_flushlag_1", b"\x00" * 16),
            (106, 1, "d_meta_only_orphan", None),
        ],
        vec_max_seq=100,
    )

    orphans = guard.find_unindexed_hnsw_orphans(str(tmp_path), "mempalace_drawers")
    assert orphans == ["d_meta_only_orphan", "d_orphan_1"]


def test_heal_unindexed_hnsw_orphans_reupserts_missing_drawers(tmp_path, monkeypatch):
    """`heal_unindexed_hnsw_orphans` must fetch documents+metadatas for each orphan
    and call `col.upsert(ids=..., documents=..., metadatas=...)`."""
    from harness import palace_hnsw_guard as guard

    _build_synthetic_palace(
        tmp_path,
        pickle_ids=["d_persisted_1"],
        sqlite_rows=[
            (1, "d_persisted_1", 10, "doc 1", {"corridor": "next_ui"}),
            (2, "d_orphan_1", 50, "orphan doc 1", {"corridor": "next_ui", "wing": "agent"}),
        ],
        queue_rows=[],
        vec_max_seq=100,
    )

    upserted = []

    class _FakeCol:
        def get(self, ids, include=None):
            return {
                "ids": list(ids),
                "documents": ["orphan doc 1" for _ in ids],
                "metadatas": [{"corridor": "next_ui", "wing": "agent"} for _ in ids],
            }

        def upsert(self, ids, documents, metadatas):
            upserted.append((list(ids), list(documents), list(metadatas)))

    monkeypatch.setattr(guard, "_open_chroma_collection", lambda _p, _c: _FakeCol())

    res = guard.heal_unindexed_hnsw_orphans(str(tmp_path), "mempalace_drawers")
    assert res["healed"] is True
    assert res["healed_count"] == 1
    assert res["orphan_ids"] == ["d_orphan_1"]
    assert len(upserted) == 1
    assert upserted[0][0] == ["d_orphan_1"]


def test_palace_search_self_heals_on_error_finding_id_and_retries(tmp_path, monkeypatch):
    """When scoped `palace.search(..., corridor='next_ui')` encounters ChromaDB's
    `InternalError: Error executing plan: Internal error: Error finding id`, it must
    invoke `heal_unindexed_hnsw_orphans`, reset the shared backend, and succeed on
    the single retry."""
    from harness import palace as h_palace

    (tmp_path / "chroma.sqlite3").write_bytes(b"sqlite")
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path))

    import mempalace.backends.chroma as mc
    monkeypatch.setattr(
        mc,
        "hnsw_capacity_status",
        lambda _p, _c: {"status": "ok", "diverged": False, "sqlite_count": 100, "hnsw_count": 99},
    )

    calls = {"query": 0, "heal": 0}

    class _RawCol:
        def query(self, query_texts, n_results, where=None):
            calls["query"] += 1
            if calls["query"] == 1:
                raise RuntimeError("Error executing plan: Internal error: Error finding id")
            return {
                "ids": [["d1"]],
                "documents": [["healed result text"]],
                "metadatas": [[{"wing": "agent", "room": "problem", "hall": "problems", "corridor": "next_ui"}]],
                "distances": [[0.25]],
            }

    class _WrapCol:
        _collection = _RawCol()

    class _Backend:
        def get_collection(self, _p, _c):
            return _WrapCol()

    monkeypatch.setattr(h_palace, "_shared_chroma_backend", lambda: _Backend())
    monkeypatch.setattr(
        h_palace,
        "heal_unindexed_hnsw_orphans",
        lambda _p, *_a, **_kw: calls.__setitem__("heal", calls["heal"] + 1) or {"healed": True, "healed_count": 1},
        raising=False,
    )

    out = h_palace.search("layout", corridor="next_ui", k=3)
    assert calls["query"] == 2
    assert calls["heal"] == 1
    assert "healed result text" in out


def test_readiness_probe_hnsw_status_heals_or_flags_unindexed_orphans(tmp_path, monkeypatch):
    """When `hnsw_capacity_status` returns `status='ok'` (within the 2,000 flush-lag
    window), `readiness._probe_hnsw_status` must check `find_unindexed_hnsw_orphans`:
    - if orphans remain after `heal_unindexed_hnsw_orphans`, it returns `status='diverged'`
      so `readiness._memory()` turns red instead of reporting a false green."""
    from harness import readiness
    from harness import palace_hnsw_guard as guard
    import mempalace.backends.chroma as mc

    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    (palace_dir / "chroma.sqlite3").write_bytes(b"sqlite")

    monkeypatch.setattr(readiness, "_probe_palace_readable", lambda _p: 148260)
    monkeypatch.setattr(
        mc,
        "hnsw_capacity_status",
        lambda _p, _c: {"status": "ok", "diverged": False, "sqlite_count": 148260, "hnsw_count": 148018},
    )

    heal_calls = []
    monkeypatch.setattr(guard, "find_unindexed_hnsw_orphans", lambda _p, _c="mempalace_drawers": ["o1", "o2"])
    monkeypatch.setattr(
        guard,
        "heal_unindexed_hnsw_orphans",
        lambda _p, _c="mempalace_drawers": heal_calls.append(_p) or {"healed": False, "healed_count": 0},
    )

    verdict = readiness._probe_hnsw_status(palace_dir)
    assert len(heal_calls) == 1
    assert verdict["status"] == "diverged"
    assert verdict["diverged"] is True
    assert verdict["unindexed_orphans"] == 2



def test_read_palace_queue_pending_counts_unflushed_embeddings_queue_and_prunes_acquire_write(tmp_path):
    """`read_palace_queue_pending` must return the unflushed `embeddings_queue` depth
    (`seq_id > max_seq_id` for `mempalace_drawers` VECTOR segment) instead of counting
    `acquire_write` lock rows, and must prune stale `acquire_write` rows (`id > 1`)."""
    from harness.palace_hnsw_guard import read_palace_queue_pending

    db_path = tmp_path / "chroma.sqlite3"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE acquire_write (id INTEGER PRIMARY KEY, lock_status INTEGER NOT NULL);
        CREATE TABLE collections (id TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE segments (id TEXT PRIMARY KEY, type TEXT NOT NULL, scope TEXT NOT NULL, collection TEXT NOT NULL);
        CREATE TABLE max_seq_id (segment_id TEXT PRIMARY KEY, seq_id INTEGER);
        CREATE TABLE embeddings_queue (
            seq_id INTEGER PRIMARY KEY,
            operation INTEGER NOT NULL,
            topic TEXT NOT NULL,
            id TEXT NOT NULL,
            vector BLOB
        );
        INSERT INTO collections VALUES ('c-drawers', 'mempalace_drawers');
        INSERT INTO segments VALUES ('seg-vec', 'hnsw', 'VECTOR', 'c-drawers');
        INSERT INTO segments VALUES ('seg-meta', 'sqlite', 'METADATA', 'c-drawers');
        INSERT INTO max_seq_id VALUES ('seg-vec', 100);
        INSERT INTO max_seq_id VALUES ('seg-meta', 103);
        INSERT INTO embeddings_queue VALUES (99, 1, 't', 'd1', X'00');
        INSERT INTO embeddings_queue VALUES (100, 1, 't', 'd2', X'00');
        INSERT INTO embeddings_queue VALUES (101, 1, 't', 'd3', X'00');
        INSERT INTO embeddings_queue VALUES (102, 1, 't', 'd4', X'00');
        INSERT INTO embeddings_queue VALUES (103, 1, 't', 'd5', X'00');
        """
    )
    conn.executemany("INSERT INTO acquire_write (lock_status) VALUES (1)", [() for _ in range(250)])
    conn.commit()
    conn.close()

    ro = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in ro.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        pending = read_palace_queue_pending(ro, tables, str(db_path))
        assert pending == 3
        remaining_locks = ro.execute("SELECT COUNT(*) FROM acquire_write").fetchone()[0]
        assert remaining_locks == 1
    finally:
        ro.close()


def test_tower_app_palace_stats_uses_read_palace_queue_pending():
    """`tower/app.py` must delegate `queue_pending` to `read_palace_queue_pending`
    and stay within the 5,653-line file ceiling."""
    import _tower_source
    app_py = Path(__file__).resolve().parent.parent / "tower" / "app.py"
    src = _tower_source.read()   # the palace routes live in tower/app_palace.py
    assert "read_palace_queue_pending" in src
    assert "SELECT COUNT(*) FROM acquire_write" not in src
    assert len(app_py.read_text(encoding="utf-8").splitlines()) <= 5653


def test_read_palace_queue_pending_skips_write_prune_at_or_below_100_rows(tmp_path):
    """`read_palace_queue_pending` must stay 100% read-only when `acquire_write`
    has <= 100 rows, and only prune `WHERE id > 1` once `COUNT(*) > 100`."""
    from harness.palace_hnsw_guard import read_palace_queue_pending

    db_path = tmp_path / "chroma.sqlite3"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE acquire_write (id INTEGER PRIMARY KEY, lock_status INTEGER NOT NULL);")
    conn.executemany("INSERT INTO acquire_write (lock_status) VALUES (1)", [() for _ in range(50)])
    conn.commit()
    conn.close()

    ro = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in ro.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        pending = read_palace_queue_pending(ro, tables, str(db_path))
        assert pending == 0
        remaining_locks = ro.execute("SELECT COUNT(*) FROM acquire_write").fetchone()[0]
        assert remaining_locks == 50
    finally:
        ro.close()


def test_palace_add_drawer_offloads_blocking_steps_to_thread():
    """`harness/palace.py` and `harness/tools.py` must offload blocking ChromaDB
    calls (`_stamp_corridor_for_batch`, `_drawer_visible`, `_scars.scan_wound_class`)
    via `asyncio.to_thread` so `palace_add_drawer` / `mine_batch_dir` never stall `mind-loop`."""
    palace_src = (Path(__file__).resolve().parent.parent / "harness" / "palace.py").read_text(encoding="utf-8")
    tools_src = (Path(__file__).resolve().parent.parent / "harness" / "tools.py").read_text(encoding="utf-8")
    assert "to_thread(_stamp_corridor_for_batch" in palace_src
    assert "to_thread(_drawer_visible" in palace_src
    assert "to_thread" in tools_src

