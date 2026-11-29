"""Nine Invariants Wave 3 — update_check acceptance tests (B4).

Covers:
  B4a: Cold boot with monotonic uptime < _CHECK_INTERVAL (1800s) must still
       trigger an initial update check (_last_check_ts starts as None, not 0.0).
  B4b: check() must be genuinely non-blocking (never .join() a slow fetch).
  B4c: Single-flight guard prevents spawning duplicate concurrent fetch threads.
"""
from __future__ import annotations

import threading
import time


def test_b4_cold_boot_low_monotonic_triggers_check(tmp_path, monkeypatch):
    """When system uptime (time.monotonic()) is 42s (< 1800s), the first check()
    must still launch a background fetch instead of treating the cache as fresh."""
    from harness import update_check as uc

    fetched = threading.Event()

    def _fake_fetch():
        fetched.set()
        return {"version": "9.9.9-mind"}

    monkeypatch.setattr(uc, "_last_check_ts", None, raising=False)
    monkeypatch.setattr(uc, "_remote_version", None)
    monkeypatch.setattr(uc, "_in_flight", False, raising=False)
    monkeypatch.setattr(uc, "_fetch_manifest", _fake_fetch)
    monkeypatch.setattr(uc, "urgent_notice", lambda *a, **k: None)
    monkeypatch.setattr(uc.time, "monotonic", lambda: 42.0)

    # Confirm default module state is None (not 0.0) by reloading or checking contract
    # Here we also verify that _last_check_ts=None triggers fetch at monotonic=42.0.
    mind = tmp_path / "mind"
    mind.mkdir()
    (mind / ".version").write_text("1.0.0-mind", encoding="utf-8")

    uc.check(data_dir=tmp_path)
    assert fetched.wait(timeout=1.0), "cold-boot check did not trigger background fetch"


def test_b4_initial_last_check_ts_is_none():
    """Module-level _last_check_ts must initialize to None, not 0.0, so cold-boot
    machines with low monotonic clocks are never blinded for 30 minutes."""
    import ast
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "harness" / "update_check.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    found = None
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "_last_check_ts":
            found = ast.literal_eval(node.value)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "_last_check_ts":
                    found = ast.literal_eval(node.value)
    assert found is None, f"expected _last_check_ts initial value None, got {found!r}"


def test_b4_check_is_non_blocking_on_slow_fetch(tmp_path, monkeypatch):
    """check() must return immediately (< 0.25s) even when _fetch_manifest blocks."""
    from harness import update_check as uc

    release = threading.Event()
    started = threading.Event()

    def _slow_fetch():
        started.set()
        release.wait(timeout=5.0)
        return {"version": "9.9.9-mind"}

    monkeypatch.setattr(uc, "_last_check_ts", None, raising=False)
    monkeypatch.setattr(uc, "_remote_version", None)
    monkeypatch.setattr(uc, "_in_flight", False, raising=False)
    monkeypatch.setattr(uc, "_fetch_manifest", _slow_fetch)
    monkeypatch.setattr(uc, "urgent_notice", lambda *a, **k: None)

    t0 = time.monotonic()
    res = uc.check(data_dir=tmp_path)
    elapsed = time.monotonic() - t0
    release.set()

    assert res is None
    assert elapsed < 0.25, f"update_check.check() blocked for {elapsed:.2f}s (must never .join())"
    assert started.wait(timeout=1.0)


def test_b4_single_flight_prevents_duplicate_threads(tmp_path, monkeypatch):
    """Concurrent check() calls while a fetch is already in flight must not spawn
    a second background fetch thread."""
    from harness import update_check as uc

    release = threading.Event()
    calls = []

    def _slow_fetch():
        calls.append(1)
        release.wait(timeout=5.0)
        return {"version": "9.9.9-mind"}

    monkeypatch.setattr(uc, "_last_check_ts", None, raising=False)
    monkeypatch.setattr(uc, "_remote_version", None)
    monkeypatch.setattr(uc, "_in_flight", False, raising=False)
    monkeypatch.setattr(uc, "_fetch_manifest", _slow_fetch)
    monkeypatch.setattr(uc, "urgent_notice", lambda *a, **k: None)

    uc.check(data_dir=tmp_path)
    uc.check(data_dir=tmp_path)
    uc.check(data_dir=tmp_path)
    time.sleep(0.05)
    release.set()
    time.sleep(0.05)

    assert len(calls) == 1, f"expected 1 single-flight fetch, got {len(calls)}"
