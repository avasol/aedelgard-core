"""Wave 5 E4 acceptance tests: sane default parallel cap in harness/drone_service.py."""
from __future__ import annotations

from harness import drone_service as ds


def test_e4_default_max_parallel_is_sane_not_500(monkeypatch):
    monkeypatch.delenv("AEDELGARD_DRONE_MAX_PARALLEL", raising=False)
    cap = ds._max_parallel()
    assert 16 <= cap <= 24, f"Expected sane default parallel cap in [16, 24], got {cap}"


def test_e4_invalid_env_falls_back_to_sane_default(monkeypatch):
    monkeypatch.setenv("AEDELGARD_DRONE_MAX_PARALLEL", "not-a-number")
    cap = ds._max_parallel()
    assert 16 <= cap <= 24, f"Expected sane fallback parallel cap in [16, 24], got {cap}"


def test_e4_explicit_env_override_still_works(monkeypatch):
    monkeypatch.setenv("AEDELGARD_DRONE_MAX_PARALLEL", "8")
    assert ds._max_parallel() == 8
