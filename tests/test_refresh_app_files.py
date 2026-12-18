"""Untouched stock files are refreshed to this release's text; edited ones stay.

packaging/common/body_launch.refresh_app_files (2026-12-18): an untouched
SOUL.md copied from a persona template becomes that template's new text, and
an untouched MEMORY.md or first-run hint becomes the new one.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "packaging" / "common"))
import body_launch  # noqa: E402


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def test_every_target_ships_and_no_current_file_is_listed_as_old():
    for rel, by_hash in body_launch._REFRESHED_APP_FILES.items():
        for old, new_rel in by_hash.items():
            new = REPO_ROOT / new_rel
            assert new.is_file(), new_rel
            assert _sha(new.read_bytes()) != old, f"{rel}: the current {new_rel} would be refreshed forever"


def test_an_untouched_copy_is_replaced_and_an_edited_one_kept(tmp_path, monkeypatch):
    res = tmp_path / "res"
    (res / "config").mkdir(parents=True)
    (res / "config" / "MEMORY.md").write_bytes(b"new template\n")
    data = tmp_path / "data"
    (data / "config").mkdir(parents=True)
    old = b"old template\n"
    monkeypatch.setattr(body_launch, "_REFRESHED_APP_FILES",
                        {"config/MEMORY.md": {_sha(old): "config/MEMORY.md"}})

    (data / "config" / "MEMORY.md").write_bytes(old)
    assert body_launch.refresh_app_files(data, res) == 1
    assert (data / "config" / "MEMORY.md").read_bytes() == b"new template\n"
    assert body_launch.refresh_app_files(data, res) == 0          # idempotent

    (data / "config" / "MEMORY.md").write_bytes(old + b"- my person is called Ana\n")
    assert body_launch.refresh_app_files(data, res) == 0
    assert b"Ana" in (data / "config" / "MEMORY.md").read_bytes()


def test_a_route_a_mind_update_wins_over_the_shell_bundle(tmp_path, monkeypatch):
    res, data = tmp_path / "res", tmp_path / "data"
    for root, text in ((res, b"shell\n"), (data / "mind", b"mind\n")):
        (root / "config").mkdir(parents=True)
        (root / "config" / "first_run_demo.txt").write_bytes(text)
    (data / "config").mkdir(parents=True, exist_ok=True)
    (data / "config" / "first_run_demo.txt").write_bytes(b"old\n")
    monkeypatch.setattr(body_launch, "_REFRESHED_APP_FILES",
                        {"config/first_run_demo.txt": {_sha(b"old\n"): "config/first_run_demo.txt"}})
    body_launch.refresh_app_files(data, res)
    assert (data / "config" / "first_run_demo.txt").read_bytes() == b"mind\n"


def test_refresh_app_files_writes_atomically_via_replace(tmp_path, monkeypatch):
    import os
    res, data = tmp_path / "res", tmp_path / "data"
    (res / "config").mkdir(parents=True)
    (res / "config" / "MEMORY.md").write_bytes(b"new atomic template\n")
    (data / "config").mkdir(parents=True)
    old = b"old template\n"
    target = data / "config" / "MEMORY.md"
    target.write_bytes(old)
    monkeypatch.setattr(body_launch, "_REFRESHED_APP_FILES",
                        {"config/MEMORY.md": {_sha(old): "config/MEMORY.md"}})

    replaced = []
    real_replace = os.replace

    def _spy_replace(src, dst):
        replaced.append((Path(src), Path(dst)))
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _spy_replace)
    assert body_launch.refresh_app_files(data, res) == 1
    assert target.read_bytes() == b"new atomic template\n"
    assert len(replaced) == 1 and replaced[0][1] == target
    assert [p.name for p in (data / "config").iterdir()] == ["MEMORY.md"]
