"""Blind mind vault, body side — the seal must hold (2026-07-06)."""

import io
import zipfile

import pytest

from harness.mind_sync import (
    MAGIC, seal_mind, unseal_mind, build_mind_zip, restore_mind_zip,
)

AEDK = "aedk_test_0123456789abcdef"


def test_seal_round_trip():
    pt = b"the mind, zipped" * 100
    blob = seal_mind(AEDK, pt)
    # Since the AEDMIND2 cut we always WRITE v2. The v1 magic is still
    # honoured on read for old vaults — but new seals start with v2.
    assert blob.startswith(b"AEDMIND2")
    assert pt not in blob                  # nothing leaks in the clear
    assert unseal_mind(AEDK, blob) == pt


def test_wrong_key_refused():
    blob = seal_mind(AEDK, b"secret mind")
    with pytest.raises(ValueError, match="does not open"):
        unseal_mind("aedk_someone_else_entirely", blob)


def test_two_seals_differ():
    # fresh salt+nonce per seal — same mind never yields the same ciphertext
    assert seal_mind(AEDK, b"same mind") != seal_mind(AEDK, b"same mind")


def test_bad_magic_refused():
    with pytest.raises(ValueError, match="AEDMIND"):
        unseal_mind(AEDK, b"PK\x03\x04not-sealed-at-all" * 10)


def test_empty_aedk_refused():
    with pytest.raises(ValueError, match="aedk"):
        seal_mind("", b"mind")


def _mind_tree(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "SOUL.md").write_text("# soul")
    (tmp_path / "config" / ".env").write_text("SECRET=1")
    (tmp_path / "config" / "keyring.json").write_text("{}")
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "2026-07-06.md").write_text("- a day")
    (tmp_path / "palace" / "chroma_cache").mkdir(parents=True)
    (tmp_path / "palace" / "chroma_cache" / "blob.bin").write_bytes(b"x")
    (tmp_path / "palace" / "kg.sqlite").write_bytes(b"sqlite")
    return tmp_path


def test_zip_policy_mind_travels_locks_stay(tmp_path):
    zb = build_mind_zip(_mind_tree(tmp_path))
    names = zipfile.ZipFile(io.BytesIO(zb)).namelist()
    assert "config/SOUL.md" in names
    assert "memory/2026-07-06.md" in names
    assert "palace/kg.sqlite" in names
    assert "MANIFEST.json" in names
    assert not any(".env" in n or "keyring" in n or "chroma_cache" in n
                   for n in names)


def test_restore_round_trip(tmp_path):
    zb = build_mind_zip(_mind_tree(tmp_path / "src"))
    dst = tmp_path / "dst"
    dst.mkdir()
    n = restore_mind_zip(dst, zb)
    assert n == 3
    assert (dst / "config" / "SOUL.md").read_text() == "# soul"
    assert not (dst / "config" / ".env").exists()


def test_restore_rejects_traversal(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("config/../../evil.md", "gotcha")
    with pytest.raises(ValueError, match="unsafe path"):
        restore_mind_zip(tmp_path, buf.getvalue())


def test_restore_ignores_foreign_areas(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("config/SOUL.md", "# soul")
        z.writestr("somewhere/else.md", "not a mind area")
    assert restore_mind_zip(tmp_path, buf.getvalue()) == 1
    assert not (tmp_path / "somewhere").exists()


def test_full_pipeline_seal_of_real_zip(tmp_path):
    src = _mind_tree(tmp_path / "src")
    blob = seal_mind(AEDK, build_mind_zip(src))
    dst = tmp_path / "dst"
    dst.mkdir()
    assert restore_mind_zip(dst, unseal_mind(AEDK, blob)) == 3
