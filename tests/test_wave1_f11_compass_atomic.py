"""Wave 1 (F11) acceptance tests: atomic corridors.json writes and corrupt-file overwrite refusal."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from harness import compass


@pytest.fixture
def isolated_compass(tmp_path, monkeypatch):
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    monkeypatch.setattr("harness.palace._palace_path", lambda: str(palace_dir))
    monkeypatch.setattr(compass, "_kg", lambda *args: None)
    return tmp_path / "corridors.json"


def test_save_uses_atomic_replace(isolated_compass, monkeypatch):
    replaced = []
    real_replace = os.replace

    def _spy_replace(src, dst):
        replaced.append((Path(src), Path(dst)))
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _spy_replace)

    compass.set_compass("wave-one", bearing="testing atomic writes", set_by="user")

    assert len(replaced) == 1
    src, dst = replaced[0]
    assert dst == isolated_compass
    assert src.parent == isolated_compass.parent
    assert isolated_compass.is_file()


def test_set_compass_refuses_to_overwrite_corrupt_registry(isolated_compass):
    corrupt_bytes = "{not valid json — truncated mid-write"
    isolated_compass.write_text(corrupt_bytes, encoding="utf-8")

    # Read path stays graceful (does not crash boot)
    assert compass.current() is None

    # Write paths must REFUSE to silently wipe the corrupt file
    with pytest.raises((ValueError, RuntimeError)):
        compass.set_compass("new-heading", bearing="should not wipe history")

    assert isolated_compass.read_text(encoding="utf-8") == corrupt_bytes


def test_clear_compass_refuses_to_overwrite_corrupt_registry(isolated_compass):
    corrupt_bytes = '{"unexpected": "dict instead of list"}'
    isolated_compass.write_text(corrupt_bytes, encoding="utf-8")

    with pytest.raises((ValueError, RuntimeError)):
        compass.clear_compass(reason="should not wipe")

    assert isolated_compass.read_text(encoding="utf-8") == corrupt_bytes
