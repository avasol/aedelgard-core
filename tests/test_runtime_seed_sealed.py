"""SPEC_runtime_seed.md §7 — the sealed seed (macOS notary). Planner-written."""
import hashlib
import importlib.util
from pathlib import Path

import pytest

from harness import runtime as rt
from tests.test_runtime_seed import (BLOB, FILENAME, KEY, WHEELS, Runs, _no_fetch,
                                     _pins, _sha)

ROOT = Path(__file__).resolve().parent.parent
HEADER = b"AEDELGARD-SEED/1\n"


def _stager():
    spec = importlib.util.spec_from_file_location("runtime_seed_sealed_t", ROOT / "packaging" / "runtime_seed.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


def _sealed_seed(tmp_path, blob=BLOB, header=HEADER):
    seed = tmp_path / "seed"; seed.mkdir(parents=True, exist_ok=True)
    (seed / (FILENAME + ".sealed")).write_bytes(header + blob)
    for n, b in WHEELS.items():
        (seed / f"{n}-1.0-py3-none-any.whl.sealed").write_bytes(header + b)
    return seed


def test_constants():
    assert rt.SEAL_HEADER == HEADER
    assert rt.SEALED_SUFFIX == ".sealed"


def test_sealed_seed_bytes_are_the_pinned_bytes(tmp_path):
    seed = _sealed_seed(tmp_path)
    assert rt._seed_bytes(seed, FILENAME, _sha(BLOB)) == BLOB


def test_plain_seed_still_wins(tmp_path):
    seed = _sealed_seed(tmp_path)
    (seed / FILENAME).write_bytes(BLOB)
    assert rt._seed_bytes(seed, FILENAME, _sha(BLOB)) == BLOB


def test_sealed_wrong_header_or_sha_falls_back(tmp_path):
    seed = _sealed_seed(tmp_path, header=b"NOT-A-SEAL/1\n")
    assert rt._seed_bytes(seed, FILENAME, _sha(BLOB)) is None
    seed2 = _sealed_seed(tmp_path / "x", blob=b"tampered")
    assert rt._seed_bytes(seed2, FILENAME, _sha(BLOB)) is None


def test_install_from_sealed_seed_never_touches_network(tmp_path):
    data = tmp_path / "d"; runs = Runs()
    st = rt.install(data, fetch=_no_fetch, pins=_pins(), key=KEY, run=runs, seed=_sealed_seed(tmp_path))
    assert st["installed"] and st["current"] and st["source"] == "seed"
    assert sorted(st["tools"]) == ["pluggy", "pytest"]


def _fetch(url):
    return BLOB if url.endswith(".tar.gz") else WHEELS[url.rsplit("/", 1)[-1].split("-")[0]]


def test_stage_sealed_writes_only_sealed_files(tmp_path):
    rs = _stager(); out = tmp_path / "seed"
    paths = rs.stage(KEY, out, pins=_pins(), fetch=_fetch, sealed=True)
    assert sorted(p.name for p in paths) == sorted(
        [FILENAME + ".sealed", "pluggy-1.0-py3-none-any.whl.sealed", "pytest-1.0-py3-none-any.whl.sealed"])
    assert sorted(p.name for p in out.iterdir()) == sorted(p.name for p in paths)
    raw = (out / (FILENAME + ".sealed")).read_bytes()
    assert raw.startswith(HEADER) and raw[len(HEADER):] == BLOB
    assert not raw.startswith(b"\x1f\x8b")


def test_stage_sealed_is_idempotent(tmp_path):
    rs = _stager(); out = tmp_path / "seed"; fetched = []
    rs.stage(KEY, out, pins=_pins(), fetch=_fetch, sealed=True)
    rs.stage(KEY, out, pins=_pins(), fetch=lambda u: fetched.append(u) or _fetch(u), sealed=True)
    assert fetched == []


def test_stage_default_is_plain(tmp_path):
    rs = _stager(); out = tmp_path / "seed"
    rs.stage(KEY, out, pins=_pins(), fetch=_fetch)
    assert (out / FILENAME).read_bytes() == BLOB
    assert not list(out.glob("*.sealed"))


def test_stage_sealed_cli_flag(tmp_path, monkeypatch):
    rs = _stager(); seen = {}
    monkeypatch.setattr(rs, "stage", lambda key, out, **kw: seen.update(kw) or [])
    rs.main(["--key", KEY, "--out", str(tmp_path / "s"), "--sealed"])
    assert seen.get("sealed") is True


def test_mac_driver_seals_and_others_do_not():
    mac = (ROOT / "packaging/mac/build_app.sh").read_text(encoding="utf-8")
    assert "runtime_seed.py" in mac and "--sealed" in mac
    for other in ("packaging/linux/build_appimage.sh", "packaging/windows/build_msix.ps1"):
        assert "--sealed" not in (ROOT / other).read_text(encoding="utf-8")
