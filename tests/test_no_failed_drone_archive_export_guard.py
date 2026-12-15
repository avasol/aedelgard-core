"""Acceptance test: test_pre_push_hook_classified_as_non_shipped_tooling skips cleanly when packaging/release.py is absent (public export)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import pytest


def _load_target():
    p = Path(__file__).resolve().parent / "test_no_failed_drone_archive.py"
    spec = importlib.util.spec_from_file_location("_test_no_failed_drone_archive_mod", p)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_pre_push_hook_classification_skips_without_release_py(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_target()
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    with pytest.raises(pytest.skip.Exception):
        mod.test_pre_push_hook_classified_as_non_shipped_tooling()
