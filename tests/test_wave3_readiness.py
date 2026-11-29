"""Nine Invariants Wave 3 — Readiness HNSW probe cache & non-blocking lock tests (I-061).

Covers I-061:
  I-061a: Repeated /api/readiness polls when palace files are unchanged reuse
          the cached HNSW status instead of re-unpickling/loading HNSW every 20s.
  I-061b: When a probe is already in flight (_HNSW_PROBE_LOCK held) or a palace
          mine lock is active, _probe_hnsw_status returns immediately without
          blocking or invoking hnsw_capacity_status concurrently.
  I-061c: When chroma.sqlite3 changes on disk, the cached verdict invalidates
          and re-probes honestly.
"""
from __future__ import annotations

import os
import time


def test_i061_probe_hnsw_status_caches_unchanged_palace(tmp_path, monkeypatch):
    """Repeated calls to _probe_hnsw_status with unchanged palace files must
    call hnsw_capacity_status only once."""
    from harness import readiness
    import mempalace.backends.chroma as mc

    p = tmp_path / "palace"
    p.mkdir()
    db = p / "chroma.sqlite3"
    db.write_bytes(b"sqlite-v1")

    calls = {"n": 0}

    def _fake_status(palace_dir, collection):
        calls["n"] += 1
        return {
            "status": "ok",
            "diverged": False,
            "sqlite_count": 100,
            "hnsw_count": 100,
            "divergence": 0,
        }

    monkeypatch.setattr(mc, "hnsw_capacity_status", _fake_status)
    monkeypatch.setattr(readiness, "_check_and_heal_orphans", lambda _d, v: v)
    if hasattr(readiness, "_HNSW_PROBE_CACHE"):
        readiness._HNSW_PROBE_CACHE.clear()

    v1 = readiness._probe_hnsw_status(p)
    v2 = readiness._probe_hnsw_status(p)
    v3 = readiness._probe_hnsw_status(p)

    assert v1 == v2 == v3
    assert v1["status"] == "ok"
    assert calls["n"] == 1, f"expected 1 cached probe call, got {calls['n']}"


def test_i061_probe_hnsw_status_skips_when_probe_lock_held(tmp_path, monkeypatch):
    """If another thread already holds _HNSW_PROBE_LOCK, _probe_hnsw_status must
    return immediately without blocking or calling hnsw_capacity_status."""
    from harness import readiness
    import mempalace.backends.chroma as mc

    assert hasattr(readiness, "_HNSW_PROBE_LOCK"), "readiness must expose non-blocking _HNSW_PROBE_LOCK"

    p = tmp_path / "palace"
    p.mkdir()
    (p / "chroma.sqlite3").write_bytes(b"sqlite-v1")

    calls = {"n": 0}
    monkeypatch.setattr(mc, "hnsw_capacity_status", lambda *a, **k: calls.__setitem__("n", calls["n"] + 1) or {"status": "ok", "diverged": False})

    with readiness._HNSW_PROBE_LOCK:
        t0 = time.monotonic()
        res = readiness._probe_hnsw_status(p)
        elapsed = time.monotonic() - t0

    assert elapsed < 0.2, f"_probe_hnsw_status blocked for {elapsed:.2f}s while lock was held"
    assert calls["n"] == 0, "hnsw_capacity_status was invoked while _HNSW_PROBE_LOCK was held"


def test_i061_probe_hnsw_status_invalidates_when_db_changes(tmp_path, monkeypatch):
    """When chroma.sqlite3 changes on disk (size/mtime), the cache invalidates
    and re-probes honestly."""
    from harness import readiness
    import mempalace.backends.chroma as mc

    p = tmp_path / "palace"
    p.mkdir()
    db = p / "chroma.sqlite3"
    db.write_bytes(b"sqlite-v1")

    calls = {"n": 0}

    def _fake_status(palace_dir, collection):
        calls["n"] += 1
        return {
            "status": "ok" if calls["n"] == 1 else "diverged",
            "diverged": calls["n"] != 1,
            "sqlite_count": 100 + calls["n"],
            "hnsw_count": 100,
            "divergence": 0 if calls["n"] == 1 else 2,
        }

    monkeypatch.setattr(mc, "hnsw_capacity_status", _fake_status)
    monkeypatch.setattr(readiness, "_check_and_heal_orphans", lambda _d, v: v)
    if hasattr(readiness, "_HNSW_PROBE_CACHE"):
        readiness._HNSW_PROBE_CACHE.clear()

    v1 = readiness._probe_hnsw_status(p)
    assert v1["status"] == "ok"
    assert calls["n"] == 1

    # Mutate sqlite file size + mtime
    db.write_bytes(b"sqlite-v2-changed-size")
    st = db.stat()
    os.utime(db, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))

    v2 = readiness._probe_hnsw_status(p)
    assert calls["n"] == 2, "cache did not invalidate after chroma.sqlite3 changed"
    assert v2["status"] == "diverged"
