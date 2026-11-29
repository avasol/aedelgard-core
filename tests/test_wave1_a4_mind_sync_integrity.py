"""Wave 1 (A4) acceptance tests: backup/sync quarantine exclusion and corridors.json inclusion."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from harness import mind_sync


def test_exclude_patterns_catch_prefixed_corrupt_and_drift_segments():
    # Exact format created by palace_hnsw_guard: <segment>.corrupt-<stamp> / <segment>.drift-<stamp>
    assert mind_sync._is_excluded(Path("palace/palace.corrupt-20260801/data.bin")) is True
    assert mind_sync._is_excluded(Path("palace/abc123.drift-20261121/index.bin")) is True
    assert mind_sync._is_excluded(Path("palace/.corrupt-20260801/data.bin")) is True
    assert mind_sync._is_excluded(Path("palace/.drift-20261121/index.bin")) is True
    assert mind_sync._is_excluded(Path("palace/pre_vacuum_backup_2026.sqlite3")) is True
    # Normal palace files must NOT be excluded
    assert mind_sync._is_excluded(Path("palace/chroma.sqlite3")) is False


def test_corridors_json_rides_in_mind_zip_and_restores(tmp_path):
    assert "corridors.json" in mind_sync._INCLUDE_ROOT_FILES

    src = tmp_path / "src"
    (src / "config").mkdir(parents=True)
    (src / "palace").mkdir(parents=True)
    (src / "config" / "SOUL.md").write_text("soul\n", encoding="utf-8")
    (src / "corridors.json").write_text('[{"name": "alpha", "slug": "alpha", "closed_at": null}]', encoding="utf-8")
    # Also place a prefixed corrupt snapshot inside palace/ — must NOT be packed
    corrupt_dir = src / "palace" / "segment.corrupt-20261121"
    corrupt_dir.mkdir(parents=True)
    (corrupt_dir / "huge.bin").write_bytes(b"X" * 1024)

    blob = mind_sync.pack_mind_zip(src)
    with zipfile.ZipFile(io.BytesIO(blob), "r") as zf:
        names = set(zf.namelist())
    assert "corridors.json" in names
    assert not any(".corrupt-" in n for n in names)

    dst = tmp_path / "dst"
    dst.mkdir()
    mind_sync.restore_mind_zip(dst, blob)
    assert (dst / "corridors.json").is_file()
    assert '"alpha"' in (dst / "corridors.json").read_text(encoding="utf-8")
