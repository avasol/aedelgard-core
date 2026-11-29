"""Acceptance tests for I-046:
1. `harness/palace.py` guards `quarantine_invalid_hnsw_metadata` against mid-flush
   false quarantines (active `mine_palace_lock`, fresh metadata/payload write `< 15s`,
   or transient `UnicodeDecodeError` / `ValueError` during concurrent flush).
2. `harness/palace.py` provides `restore_falsely_quarantined_hnsw(palace_path)` to
   recover a healthy `.corrupt-*` segment when the active segment has fewer elements.
3. `harness/readiness.py:_memory()` checks `hnsw_capacity_status` so `status == "diverged"`
   surfaces honestly (`ok: False`, naming the divergence) instead of reporting a false
   green `palace readable`.
"""
from __future__ import annotations

import os
import pickle
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class _Loop:
    def is_running(self):
        return True


class _Sched:
    _loop = _Loop()


def test_mid_flush_unicode_decode_error_is_not_quarantined(tmp_path, monkeypatch):
    """When index_metadata.pickle is read mid-flush and raises UnicodeDecodeError
    (a subclass of ValueError, not UnpicklingError/EOFError), the guard must treat
    it as a transient mid-write read on a fresh file and NOT rename the segment
    to .corrupt-*."""
    from harness import palace as h_palace
    import mempalace.backends.chroma as mc

    h_palace.install_hnsw_quarantine_guard()

    seg_id = "f0dc3b50-884d-496e-a285-785f1ec0d52b"
    seg_dir = tmp_path / seg_id
    seg_dir.mkdir()
    meta_path = seg_dir / "index_metadata.pickle"
    # Write truncated UTF-8 bytes inside a pickle stream to trigger UnicodeDecodeError
    # Proto 4 (\x80\x04), short binunicode of length 10 (\x8c\x0a), followed by invalid UTF-8 0xe6 0x00
    meta_path.write_bytes(b"\x80\x04\x8c\x0ahello\xe6\x00world.")
    (seg_dir / "data_level0.bin").write_bytes(b"\x00" * 4096)

    moved = mc.quarantine_invalid_hnsw_metadata(str(tmp_path))
    assert moved == [], f"Fresh mid-flush segment was wrongly quarantined: {moved}"
    assert seg_dir.is_dir(), "Segment directory must remain in place during mid-flush window"


def test_old_genuinely_corrupt_metadata_is_still_quarantined(tmp_path):
    """A segment whose index_metadata.pickle is NOT recently written (e.g. > 30s old)
    and is genuinely corrupt must still be quarantined."""
    from harness import palace as h_palace
    import mempalace.backends.chroma as mc

    h_palace.install_hnsw_quarantine_guard()

    seg_id = "11111111-2222-3333-4444-555555555555"
    seg_dir = tmp_path / seg_id
    seg_dir.mkdir()
    meta_path = seg_dir / "index_metadata.pickle"
    meta_path.write_bytes(b"not-a-valid-pickle-at-all")
    old_time = time.time() - 120.0
    os.utime(meta_path, (old_time, old_time))
    os.utime(seg_dir, (old_time, old_time))

    moved = mc.quarantine_invalid_hnsw_metadata(str(tmp_path))
    assert len(moved) == 1
    assert not seg_dir.exists()
    assert Path(moved[0]).is_dir()


def test_restore_falsely_quarantined_hnsw_recovers_healthy_corrupt_dir(tmp_path):
    """When a `.corrupt-*` directory is actually healthy and holds far more elements
    than the tiny replacement segment directory, `restore_falsely_quarantined_hnsw`
    restores the healthy segment and moves the tiny replacement aside."""
    from harness import palace as h_palace

    seg_id = "f0dc3b50-884d-496e-a285-785f1ec0d52b"
    active_dir = tmp_path / seg_id
    corrupt_dir = tmp_path / f"{seg_id}.corrupt-20261112-140032"
    active_dir.mkdir()
    corrupt_dir.mkdir()

    # Active replacement has only 2 elements
    small_payload = {
        "dimensionality": 384,
        "total_elements_added": 2,
        "id_to_label": {"id1": 1, "id2": 2},
        "label_to_id": {1: "id1", 2: "id2"},
    }
    (active_dir / "index_metadata.pickle").write_bytes(pickle.dumps(small_payload, protocol=4))
    (active_dir / "data_level0.bin").write_bytes(b"\x01" * 8192)
    (active_dir / "link_lists.bin").write_bytes(b"\x01" * 128)
    (active_dir / "header.bin").write_bytes(b"\x01" * 100)
    (active_dir / "length.bin").write_bytes(b"\x01" * 64)

    # Falsely quarantined directory has 100 elements and is healthy
    id_to_label = {f"id_{i}": i for i in range(1, 101)}
    label_to_id = {i: f"id_{i}" for i in range(1, 101)}
    large_payload = {
        "dimensionality": 384,
        "total_elements_added": 100,
        "id_to_label": id_to_label,
        "label_to_id": label_to_id,
    }
    (corrupt_dir / "index_metadata.pickle").write_bytes(pickle.dumps(large_payload, protocol=4))
    (corrupt_dir / "data_level0.bin").write_bytes(b"\x01" * 65536)
    (corrupt_dir / "link_lists.bin").write_bytes(b"\x01" * 512)
    (corrupt_dir / "header.bin").write_bytes(b"\x01" * 100)
    (corrupt_dir / "length.bin").write_bytes(b"\x01" * 400)

    result = h_palace.restore_falsely_quarantined_hnsw(str(tmp_path))
    assert result["restored"] is True
    assert result["restored_count"] == 100
    assert result["replaced_count"] == 2
    assert active_dir.is_dir()
    assert not corrupt_dir.exists()


def test_readiness_memory_reports_diverged_hnsw_index(tmp_path, monkeypatch):
    """When `chroma.sqlite3` is readable (`_probe_palace_readable` returns 143294)
    but `hnsw_capacity_status` reports `status == 'diverged'`, `readiness._memory()`
    must return `ok: False` with a detail naming the HNSW divergence instead of
    a false green `palace readable`."""
    from harness import readiness

    p = tmp_path / "palace"
    p.mkdir()
    (p / "chroma.sqlite3").write_bytes(b"sqlite")

    monkeypatch.setattr(readiness, "_probe_palace_readable", lambda _p: 143294)
    monkeypatch.setattr(
        readiness,
        "_probe_hnsw_status",
        lambda _p: {
            "status": "diverged",
            "diverged": True,
            "sqlite_count": 143294,
            "hnsw_count": 670,
            "divergence": 142624,
        },
        raising=False,
    )

    r = readiness.check(
        palace_path=str(p),
        palace_off=False,
        scheduler=_Sched(),
        tool_defs=[{}],
    )
    mem = r["checks"][0]
    assert mem["ok"] is False, f"Expected memory check to fail on diverged HNSW, got: {mem}"
    assert "diverged" in mem["detail"] or "670" in mem["detail"], mem
    assert r["ready"] is False
