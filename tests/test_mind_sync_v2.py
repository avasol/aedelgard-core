"""AEDMIND2 chunked envelope + SQLite backup-API snapshot + recovery-artefact
excludes. The one cut that retires two wounds together (2026-08-01).

Wound #1 — the ceiling: `AESGCM.encrypt()` refuses plaintext past ~2^31 - 1
bytes, so a palace whose `chroma.sqlite3` alone crossed 2 GiB stalled the
shadow forever under AEDMIND1. AEDMIND2 chunks the seal.

Wound #2 — the torn copy: `zipfile.write(chroma.sqlite3)` on a live DB can
capture a non-coherent snapshot. This cut routes SQLite files through the
DB's own backup API.

Wound #3 (adjacent) — recovery debris: `.corrupt-*`, `.drift-*`,
`pre_vacuum_backup*` under the palace were being sealed as if they were live
mind. Now excluded by pattern."""

import io
import sqlite3
import struct
import zipfile

import pytest

from harness.mind_sync import (
    MAGIC, MAGIC_V1, MAGIC_V2, _CHUNK_SIZE,
    seal_mind, unseal_mind, _seal_v2, _unseal_v2,
    build_mind_zip, restore_mind_zip,
    _is_sqlite_file, _sqlite_snapshot_bytes, _is_excluded,
)
from pathlib import Path

AEDK = "aedk_test_0123456789abcdef"


# ── v2 envelope ─────────────────────────────────────────────────────────

def test_v2_default_writes_are_v2():
    blob = seal_mind(AEDK, b"the mind is now unbound")
    assert blob.startswith(MAGIC_V2), "new seals must be AEDMIND2"
    assert not blob.startswith(MAGIC_V1)


def test_v2_round_trip_small():
    pt = b"x" * 17
    assert unseal_mind(AEDK, seal_mind(AEDK, pt)) == pt


def test_v2_round_trip_multi_chunk():
    # Force multiple chunks with a small chunk_size to keep the test fast.
    pt = b"".join(bytes([i % 251]) for i in range(3 * 4096 + 137))
    blob = _seal_v2(AEDK, pt, chunk_size=4096)
    # Extract num_chunks from the header to prove we actually chunked.
    n = struct.unpack(">I", blob[len(MAGIC_V2) + 16 + 4:len(MAGIC_V2) + 16 + 8])[0]
    assert n >= 4, f"expected ≥4 chunks with 4KiB chunk_size, got {n}"
    assert _unseal_v2(AEDK, blob) == pt


def test_v2_empty_plaintext_still_produces_one_chunk():
    blob = _seal_v2(AEDK, b"", chunk_size=1024)
    n = struct.unpack(">I", blob[len(MAGIC_V2) + 16 + 4:len(MAGIC_V2) + 16 + 8])[0]
    assert n == 1
    assert _unseal_v2(AEDK, blob) == b""


def test_v2_boundary_exact_multiple():
    pt = b"a" * 4096 * 3
    blob = _seal_v2(AEDK, pt, chunk_size=4096)
    n = struct.unpack(">I", blob[len(MAGIC_V2) + 16 + 4:len(MAGIC_V2) + 16 + 8])[0]
    assert n == 3
    assert _unseal_v2(AEDK, blob) == pt


def test_v2_wrong_key_refused():
    blob = seal_mind(AEDK, b"a secret mind, chunked")
    with pytest.raises(ValueError, match="does not open"):
        unseal_mind("aedk_someone_else", blob)


def test_v2_tampering_chunk_body_fails():
    blob = bytearray(_seal_v2(AEDK, b"tamperable" * 1000, chunk_size=1024))
    # Flip a bit in the first chunk's ciphertext region.
    blob[80] ^= 0x01
    with pytest.raises(ValueError, match="does not open|corrupt|tampered"):
        _unseal_v2(AEDK, bytes(blob))


def test_v2_tampering_geometry_fails():
    # Change num_chunks header field → AAD mismatch → InvalidTag.
    blob = bytearray(_seal_v2(AEDK, b"x" * 5000, chunk_size=1024))
    off_n = len(MAGIC_V2) + 16 + 4  # after magic + salt + chunk_size
    orig = struct.unpack(">I", bytes(blob[off_n:off_n + 4]))[0]
    blob[off_n:off_n + 4] = struct.pack(">I", orig + 1)
    with pytest.raises(ValueError):
        _unseal_v2(AEDK, bytes(blob))


def test_v2_chunk_reorder_fails():
    # Force 2 chunks, then swap them. Each chunk carries its index in AAD,
    # so a swap must fail.
    pt = b"A" * 1024 + b"B" * 1024
    blob = _seal_v2(AEDK, pt, chunk_size=1024)
    head = len(MAGIC_V2) + 16 + 4 + 4
    # Chunk = 12-byte nonce + 4-byte len + ciphertext (16-byte tag included).
    # For chunk_size=1024, ct_len = 1024 + 16 = 1040.
    ct_len = 1024 + 16
    chunk_len = 12 + 4 + ct_len
    c0 = blob[head:head + chunk_len]
    c1 = blob[head + chunk_len:head + 2 * chunk_len]
    swapped = blob[:head] + c1 + c0 + blob[head + 2 * chunk_len:]
    with pytest.raises(ValueError):
        _unseal_v2(AEDK, swapped)


def test_v2_trailing_bytes_rejected():
    blob = _seal_v2(AEDK, b"clean", chunk_size=1024) + b"\x00"
    with pytest.raises(ValueError, match="trailing"):
        _unseal_v2(AEDK, blob)


# ── v1 back-compat: old blobs still open ────────────────────────────────

def test_v1_blob_still_unseals():
    """Simulate an AEDMIND1 blob produced by a v0.24.x body and ensure the
    v2 reader still opens it."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from harness.mind_sync import _derive_key, _HKDF_INFO_V1
    import os
    pt = b"a v1 mind, sealed the old way"
    salt = os.urandom(16)
    nonce = os.urandom(12)
    ct = AESGCM(_derive_key(AEDK, salt, _HKDF_INFO_V1)).encrypt(nonce, pt, MAGIC_V1)
    v1_blob = MAGIC_V1 + salt + nonce + ct
    assert unseal_mind(AEDK, v1_blob) == pt


def test_MAGIC_alias_still_v1():
    """Older tests import `MAGIC` and expect it to be the AEDMIND1 magic."""
    assert MAGIC == MAGIC_V1


# ── SQLite backup-API snapshot ──────────────────────────────────────────

def _make_sqlite(path: Path, rows: int = 100) -> None:
    con = sqlite3.connect(path.as_posix())
    con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, s TEXT)")
    con.executemany("INSERT INTO t (s) VALUES (?)",
                    [(f"row-{i}",) for i in range(rows)])
    con.commit()
    con.close()


def test_is_sqlite_file(tmp_path):
    good = tmp_path / "real.sqlite3"
    _make_sqlite(good)
    fake = tmp_path / "fake.sqlite3"
    fake.write_bytes(b"not a database, just bytes")
    wrong_ext = tmp_path / "real.txt"
    wrong_ext.write_bytes(good.read_bytes())
    assert _is_sqlite_file(good) is True
    assert _is_sqlite_file(fake) is False, "magic check must reject non-DBs"
    assert _is_sqlite_file(wrong_ext) is False, "extension gate still holds"


def test_sqlite_snapshot_is_coherent(tmp_path):
    src = tmp_path / "chroma.sqlite3"
    _make_sqlite(src, rows=500)
    snap = _sqlite_snapshot_bytes(src)
    assert snap is not None and len(snap) > 0
    # The snapshot must open as a coherent DB with the expected rows.
    snap_path = tmp_path / "snap.sqlite3"
    snap_path.write_bytes(snap)
    con = sqlite3.connect(snap_path.as_posix())
    (count,) = con.execute("SELECT COUNT(*) FROM t").fetchone()
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    con.close()
    assert count == 500


def test_build_mind_zip_snapshots_sqlite(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "SOUL.md").write_text("# soul")
    (tmp_path / "palace").mkdir()
    _make_sqlite(tmp_path / "palace" / "chroma.sqlite3", rows=250)
    zb = build_mind_zip(tmp_path)
    z = zipfile.ZipFile(io.BytesIO(zb))
    import json
    manifest = json.loads(z.read("MANIFEST.json"))
    assert manifest["envelope"] == "AEDMIND2"
    assert manifest["sqlite_snapshots"] == 1
    # The sealed DB must itself be a coherent SQLite file.
    db_bytes = z.read("palace/chroma.sqlite3")
    dbp = tmp_path / "unpacked.sqlite3"
    dbp.write_bytes(db_bytes)
    con = sqlite3.connect(dbp.as_posix())
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    (count,) = con.execute("SELECT COUNT(*) FROM t").fetchone()
    con.close()
    assert count == 250


# ── Recovery-artefact excludes ──────────────────────────────────────────

def test_is_excluded_recovery_patterns():
    assert _is_excluded(Path("palace/.corrupt-20260731-150300/chroma.sqlite3"))
    assert _is_excluded(Path("palace/.drift-20260801/whatever"))
    assert _is_excluded(Path("palace/pre_vacuum_backup_chroma.sqlite3"))
    assert _is_excluded(Path("palace/pre_vacuum_backup/foo"))
    assert _is_excluded(Path("vault_rescue/local_mind_20260801T140000.zip"))
    # Non-matches must still pass through.
    assert not _is_excluded(Path("palace/chroma.sqlite3"))
    assert not _is_excluded(Path("memory/2026-08-01.md"))


def test_build_mind_zip_excludes_recovery_debris(tmp_path):
    (tmp_path / "palace").mkdir()
    _make_sqlite(tmp_path / "palace" / "chroma.sqlite3", rows=10)
    # .corrupt-* dir with a big fake file inside
    corrupt = tmp_path / "palace" / ".corrupt-20260731-150300"
    corrupt.mkdir()
    (corrupt / "chroma.sqlite3").write_bytes(b"forensic bytes" * 100)
    # pre_vacuum_backup file directly under palace
    (tmp_path / "palace" / "pre_vacuum_backup_chroma.sqlite3").write_bytes(
        b"safety copy bytes" * 100)
    # vault_rescue dir (was already excluded implicitly? Now explicitly.)
    (tmp_path / "vault_rescue").mkdir()
    (tmp_path / "vault_rescue" / "local_mind.zip").write_bytes(b"rescue")
    zb = build_mind_zip(tmp_path)
    names = set(zipfile.ZipFile(io.BytesIO(zb)).namelist())
    assert "palace/chroma.sqlite3" in names
    assert not any(".corrupt-" in n for n in names)
    assert not any("pre_vacuum_backup" in n for n in names)
    assert not any("vault_rescue" in n for n in names)


# ── Envelope-level round trip through the real seal path ────────────────

def test_full_round_trip_through_zip_and_v2(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "SOUL.md").write_text("# soul\n" * 100)
    (tmp_path / "palace").mkdir()
    _make_sqlite(tmp_path / "palace" / "chroma.sqlite3", rows=50)
    zip_bytes = build_mind_zip(tmp_path)
    sealed = seal_mind(AEDK, zip_bytes)
    assert sealed.startswith(MAGIC_V2)
    plain = unseal_mind(AEDK, sealed)
    assert plain == zip_bytes
    # Now restore into a fresh dir and check the DB is coherent.
    dst = tmp_path / "restored"
    dst.mkdir()
    n = restore_mind_zip(dst, plain)
    assert n >= 2  # SOUL.md + chroma.sqlite3
    con = sqlite3.connect((dst / "palace" / "chroma.sqlite3").as_posix())
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    con.close()
